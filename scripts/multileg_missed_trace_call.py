#!/usr/bin/env python3
"""
Async missed-submit trace worker for the multi-leg Morpho + Native line.

The submit path writes an unsigned exact call object after a one-block private
bundle misses. This worker replays that same executeArb calldata with
debug_traceCall at target-1 and target, then summarizes ERC20 Transfer logs by
route step. It never signs or submits transactions.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from web3 import Web3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

from optimizer.multileg_morpho_native_detector import ADDR_TO_SYMBOL, TOKENS  # noqa: E402

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TOKEN_SYMBOL_BY_ADDR = {v["address"].lower(): k for k, v in TOKENS.items()}


def _norm_addr(value: str | None) -> str:
    if not value:
        return ""
    return value.lower()


def _hex_quantity(value: Any) -> str:
    if isinstance(value, str):
        if value.startswith("0x"):
            return value
        return hex(int(value))
    return hex(int(value or 0))


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def _topic_addr(topic: str) -> str:
    if not isinstance(topic, str) or len(topic) < 42:
        return ""
    return "0x" + topic[-40:]


def _int_hex(value: str | int | None) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    text = str(value)
    if text.startswith("0x"):
        return int(text, 16)
    return int(text)


def _human(symbol: str, amount_raw: int) -> float:
    decimals = int(TOKENS.get(symbol, {}).get("decimals", 18))
    return amount_raw / 10 ** decimals


def _step_index_by_target(legs: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for idx, leg in enumerate(legs):
        target = _norm_addr(leg.get("call_target") or leg.get("target"))
        if target:
            out.setdefault(target, idx)
    return out


def _collect_transfers(call: dict[str, Any], step_by_target: dict[str, int], current_step: int | None = None) -> list[dict[str, Any]]:
    to_addr = _norm_addr(call.get("to"))
    step_index = step_by_target.get(to_addr, current_step)
    transfers: list[dict[str, Any]] = []

    for log in call.get("logs") or []:
        topics = log.get("topics") or []
        if not topics or str(topics[0]).lower() != TRANSFER_TOPIC:
            continue
        token_addr = _norm_addr(log.get("address"))
        symbol = TOKEN_SYMBOL_BY_ADDR.get(token_addr, ADDR_TO_SYMBOL.get(token_addr, token_addr))
        amount_raw = _int_hex(log.get("data"))
        transfers.append(
            {
                "step_index": step_index,
                "token": symbol,
                "token_address": token_addr,
                "from": _topic_addr(topics[1]) if len(topics) > 1 else "",
                "to": _topic_addr(topics[2]) if len(topics) > 2 else "",
                "amount_raw": amount_raw,
                "amount": _human(symbol, amount_raw) if symbol in TOKENS else None,
            }
        )

    for child in call.get("calls") or []:
        transfers.extend(_collect_transfers(child, step_by_target, step_index))
    return transfers


def _root_errors(call: dict[str, Any]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if call.get("error") or call.get("revertReason"):
        errors.append(
            {
                "from": call.get("from"),
                "to": call.get("to"),
                "type": call.get("type"),
                "error": call.get("error", ""),
                "revertReason": call.get("revertReason", ""),
                "output": call.get("output", ""),
            }
        )
    for child in call.get("calls") or []:
        errors.extend(_root_errors(child))
    return errors


def _deltas_for_address(transfers: list[dict[str, Any]], holder: str) -> dict[str, dict[str, Any]]:
    holder_l = _norm_addr(holder)
    deltas: dict[str, int] = {}
    for tr in transfers:
        token = tr["token"]
        amt = int(tr["amount_raw"])
        if _norm_addr(tr.get("to")) == holder_l:
            deltas[token] = deltas.get(token, 0) + amt
        if _norm_addr(tr.get("from")) == holder_l:
            deltas[token] = deltas.get(token, 0) - amt
    return {
        token: {
            "raw": raw,
            "amount": _human(token, raw) if token in TOKENS else None,
        }
        for token, raw in sorted(deltas.items())
    }


def _step_summary(legs: list[dict[str, Any]], transfers: list[dict[str, Any]], contract: str) -> list[dict[str, Any]]:
    contract_l = _norm_addr(contract)
    out: list[dict[str, Any]] = []
    for idx, leg in enumerate(legs):
        token_in = leg.get("token_in") or leg.get("in") or ""
        token_out = leg.get("token_out") or leg.get("out") or ""
        step_transfers = [tr for tr in transfers if tr.get("step_index") == idx]
        actual_in_raw = sum(
            int(tr["amount_raw"])
            for tr in step_transfers
            if tr.get("token") == token_in and _norm_addr(tr.get("from")) == contract_l
        )
        actual_out_raw = sum(
            int(tr["amount_raw"])
            for tr in step_transfers
            if tr.get("token") == token_out and _norm_addr(tr.get("to")) == contract_l
        )
        expected_in_raw = int(leg.get("amount_in_raw") or 0)
        expected_out_raw = int(leg.get("amount_out_raw") or 0)
        out.append(
            {
                "index": idx,
                "venue": leg.get("venue", ""),
                "pair": f"{token_in}->{token_out}",
                "target": leg.get("call_target") or leg.get("target") or "",
                "expected_in_raw": expected_in_raw,
                "expected_out_raw": expected_out_raw,
                "actual_in_from_contract_raw": actual_in_raw,
                "actual_out_to_contract_raw": actual_out_raw,
                "actual_out_minus_expected_raw": actual_out_raw - expected_out_raw,
                "actual_in": _human(token_in, actual_in_raw) if token_in in TOKENS else None,
                "actual_out": _human(token_out, actual_out_raw) if token_out in TOKENS else None,
                "expected_in": _human(token_in, expected_in_raw) if token_in in TOKENS else None,
                "expected_out": _human(token_out, expected_out_raw) if token_out in TOKENS else None,
                "transfer_count": len(step_transfers),
            }
        )
    return out


def _trace_call(w3: Web3, call_tx: dict[str, Any], block_number: int) -> dict[str, Any]:
    call_obj = {
        "from": Web3.to_checksum_address(call_tx["from"]),
        "to": Web3.to_checksum_address(call_tx["to"]),
        "data": call_tx["data"],
        "value": _hex_quantity(call_tx.get("value", 0)),
        "gas": _hex_quantity(call_tx.get("gas", 0)),
    }
    if call_tx.get("maxFeePerGas") is not None:
        call_obj["maxFeePerGas"] = _hex_quantity(call_tx.get("maxFeePerGas"))
    if call_tx.get("maxPriorityFeePerGas") is not None:
        call_obj["maxPriorityFeePerGas"] = _hex_quantity(call_tx.get("maxPriorityFeePerGas"))

    block_tag = hex(int(block_number))
    cfg = {"tracer": "callTracer", "timeout": "60s", "tracerConfig": {"withLog": True}}
    try:
        response = w3.provider.make_request("debug_traceCall", [call_obj, block_tag, cfg])
        if response.get("error"):
            return {"_trace_rpc_error": response["error"]}
        return response.get("result")
    except Exception as exc:
        return {"_trace_exception": str(exc)}


def _summarize_trace(trace: Any, block_number: int, payload: dict[str, Any]) -> dict[str, Any]:
    call_tx = payload["call_tx"]
    legs = payload.get("legs") or []
    base = {
        "block_number": block_number,
        "ok": False,
        "trace_supported": True,
        "trace_error": "",
        "root_error_count": 0,
        "transfer_count": 0,
        "contract_token_deltas": {},
        "step_summaries": [],
    }
    if not isinstance(trace, dict):
        base["trace_supported"] = False
        base["trace_error"] = f"empty_or_invalid_trace:{type(trace).__name__}"
        return base
    if trace.get("_trace_rpc_error"):
        base["trace_supported"] = False
        base["trace_error"] = trace["_trace_rpc_error"]
        return base
    if trace.get("_trace_exception"):
        base["trace_supported"] = False
        base["trace_error"] = trace["_trace_exception"]
        return base
    if trace.get("error") and not trace.get("calls") and not trace.get("logs"):
        base["trace_error"] = str(trace.get("error"))

    transfers = _collect_transfers(trace, _step_index_by_target(legs))
    errors = _root_errors(trace)
    base["ok"] = not errors and not base["trace_error"]
    base["root_error_count"] = len(errors)
    base["root_errors"] = errors[:10]
    base["transfer_count"] = len(transfers)
    base["contract_token_deltas"] = _deltas_for_address(transfers, call_tx["to"])
    base["step_summaries"] = _step_summary(legs, transfers, call_tx["to"])
    base["transfers"] = transfers
    return base


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="debug_traceCall a missed multi-leg private submit at target-1 and target.")
    p.add_argument("--trace-input", required=True)
    p.add_argument("--rpc", default=os.environ.get("ETH_RPC_HTTP", ""))
    p.add_argument("--out", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    payload_path = Path(args.trace_input)
    payload = json.loads(payload_path.read_text())
    out_path = Path(args.out or payload.get("output_json") or payload_path.with_name(payload_path.stem + "_result.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "trace_input": str(payload_path),
        "candidate_jsonl": payload.get("candidate_jsonl", ""),
        "candidate_index": payload.get("candidate_index"),
        "target_block": payload.get("target_block"),
        "tx_hash": payload.get("tx_hash", ""),
        "blocks": {},
    }
    rpc = args.rpc or payload.get("rpc") or os.environ.get("ETH_RPC_HTTP", "")
    if not rpc:
        result["status"] = "error"
        result["reason"] = "missing_rpc"
        out_path.write_text(json.dumps(_json_safe(result), indent=2, sort_keys=True) + "\n")
        return 2

    w3 = Web3(Web3.HTTPProvider(rpc))
    blocks = []
    target = int(payload.get("target_block") or 0)
    for block in [target - 1, target]:
        if block > 0 and block not in blocks:
            blocks.append(block)
    if not blocks:
        result["status"] = "error"
        result["reason"] = "missing_target_block"
        out_path.write_text(json.dumps(_json_safe(result), indent=2, sort_keys=True) + "\n")
        return 2

    for block in blocks:
        trace = _trace_call(w3, payload["call_tx"], block)
        result["blocks"][str(block)] = _summarize_trace(trace, block, payload)

    result["status"] = "ok"
    result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    out_path.write_text(json.dumps(_json_safe(result), indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
