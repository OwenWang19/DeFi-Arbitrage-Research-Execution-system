#!/usr/bin/env python3
"""
One-block private submit for a detector-produced multi-leg candidate.

This script intentionally keeps the live path narrow:
  1. load one JSONL candidate,
  2. build executeArb params,
  3. require a final mainnet eth_call,
  4. sign one EIP-1559 tx,
  5. optionally submit it as a one-block private bundle.

It does not submit public-mempool transactions and does not retry stale quotes
across later blocks.
"""

from __future__ import annotations

import argparse
import asyncio
import ast
import copy
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

from executor.flashbots_client import FlashbotsClient  # noqa: E402
from executor.multileg_morpho_native_executor import (  # noqa: E402
    ZERO_ADDR,
    MultiLegExecutor,
    NotExecutable,
    default_builders,
    load_candidate_jsonl,
    _run_async,
)

logger = logging.getLogger("multileg_private_submit")
TRACE_DIR = ROOT / "diagnostics" / "multileg_missed_traces"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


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


def _write_summary(path: str, payload: dict[str, Any]) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_json_safe(payload), indent=2, sort_keys=True) + "\n")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _effective_gas_price_wei(gas_params: dict[str, Any]) -> int:
    """Approximate paid gas price from Flashbots-style EIP-1559 params.

    FlashbotsClient.get_gas_params builds maxFee = 2 * latest_base + priority.
    The expected paid price in the current state is latest_base + priority.
    """
    priority = int(gas_params.get("maxPriorityFeePerGas") or 0)
    max_fee = int(gas_params.get("maxFeePerGas") or 0)
    base = max(0, (max_fee - priority) // 2)
    return base + priority


def _gas_cost_usdc(
    *,
    gas_estimate: int,
    gas_params: dict[str, Any],
    eth_price_usdc: float,
    multiplier: float,
) -> float:
    if gas_estimate <= 0 or eth_price_usdc <= 0:
        return 0.0
    effective_price = _effective_gas_price_wei(gas_params)
    return (float(gas_estimate) * float(effective_price) / 1e18) * float(eth_price_usdc) * max(0.0, float(multiplier))


def _extract_revert_hex(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return "0x" + value.hex()
    text = str(value)
    try:
        parsed = ast.literal_eval(text)
        if isinstance(parsed, (tuple, list)):
            for item in parsed:
                if isinstance(item, str) and item.startswith("0x"):
                    return item
    except Exception:
        pass
    matches = re.findall(r"0x[0-9a-fA-F]+", text)
    if not matches:
        return ""
    return max(matches, key=len)


def _decode_error_string(ret: bytes) -> str:
    if len(ret) < 4 + 32 + 32 or ret[:4].hex() != "08c379a0":
        return ""
    try:
        offset = int.from_bytes(ret[4:36], "big")
        start = 4 + offset
        length = int.from_bytes(ret[start:start + 32], "big")
        return ret[start + 32:start + 32 + length].decode("utf-8", "replace")
    except Exception:
        return ""


def _dex_protocol_names(cand) -> list[str]:
    names: list[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            dex_protocol = obj.get("dexProtocol")
            if isinstance(dex_protocol, dict):
                name = dex_protocol.get("dexName") or dex_protocol.get("name")
                if isinstance(name, str) and name not in names:
                    names.append(name)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    for leg in getattr(cand, "legs", []) or []:
        if getattr(leg, "venue", "") == "DexAggregator":
            walk((getattr(leg, "extra", {}) or {}).get("protocols"))
    return names


def _leg_trace_summary(cand, params) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, (leg, step) in enumerate(zip(getattr(cand, "legs", []) or [], params.steps)):
        out.append(
            {
                "index": idx,
                "venue": getattr(leg, "venue", ""),
                "token_in": getattr(leg, "token_in", ""),
                "token_out": getattr(leg, "token_out", ""),
                "amount_in_raw": int(getattr(leg, "amount_in_raw", 0) or 0),
                "amount_out_raw": int(getattr(leg, "amount_out_raw", 0) or 0),
                "source": getattr(leg, "source", ""),
                "call_target": step.target,
                "approve_spender": step.approve_spender,
                "value_wei": int(step.value),
                "extra": getattr(leg, "extra", {}) or {},
            }
        )
    return out


def _trace_call_tx(tx: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "from",
        "to",
        "data",
        "value",
        "gas",
        "maxFeePerGas",
        "maxPriorityFeePerGas",
        "chainId",
        "type",
        "nonce",
    ]
    return {key: tx[key] for key in keys if key in tx}


def _schedule_missed_trace(args, summary: dict[str, Any], tx: dict[str, Any], cand, params) -> dict[str, Any]:
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    target_block = int(summary.get("target_block") or args.target_block or 0)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    tx_hash_short = str(summary.get("tx_hash", ""))[:10].replace("0x", "")
    label = f"{stamp}_target{target_block}_{tx_hash_short or 'tx'}"
    input_path = TRACE_DIR / f"multileg_missed_trace_input_{label}.json"
    result_path = TRACE_DIR / f"multileg_missed_trace_result_{label}.json"
    log_path = TRACE_DIR / f"multileg_missed_trace_{label}.log"

    payload = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "candidate_jsonl": args.candidate_jsonl,
        "candidate_index": args.candidate_index,
        "candidate_family": getattr(cand, "family", ""),
        "shape_id": getattr(cand, "shape_id", ""),
        "size_label": getattr(cand, "size_label", ""),
        "net_profit_usdc": getattr(cand, "net_profit_usdc", 0.0),
        "target_block": target_block,
        "tx_hash": summary.get("tx_hash", ""),
        "call_tx": _trace_call_tx(tx),
        "legs": _leg_trace_summary(cand, params),
        "output_json": str(result_path),
    }
    input_path.write_text(json.dumps(_json_safe(payload), indent=2, sort_keys=True) + "\n")

    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "multileg_missed_trace_call.py"),
        "--trace-input",
        str(input_path),
        "--out",
        str(result_path),
    ]
    with log_path.open("ab") as log_file:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=log_file,
            stderr=log_file,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=os.environ.copy(),
        )
    return {
        "scheduled": True,
        "pid": proc.pid,
        "blocks": [target_block - 1, target_block] if target_block > 0 else [],
        "input_json": str(input_path),
        "result_json": str(result_path),
        "log": str(log_path),
    }


def _classify_eth_call_revert(revert_value: Any, cand) -> dict[str, Any]:
    data_hex = _extract_revert_hex(revert_value)
    result: dict[str, Any] = {
        "category": "unknown_revert",
        "raw_selector": "",
        "step_index": None,
        "step_venue": "",
        "step_pair": "",
        "dex_protocol_names": _dex_protocol_names(cand),
    }
    if not data_hex.startswith("0x") or len(data_hex) < 10:
        result["raw"] = str(revert_value)[:500]
        return result

    raw = bytes.fromhex(data_hex[2:])
    outer_selector = "0x" + raw[:4].hex()
    result["outer_selector"] = outer_selector
    inner_ret = raw
    step_index: int | None = None

    if outer_selector == "0xad4a0872" and len(raw) >= 4 + 32 + 32:
        # StepCallFailed(uint256 index, bytes ret)
        payload = raw[4:]
        step_index = int.from_bytes(payload[:32], "big")
        offset = int.from_bytes(payload[32:64], "big")
        if offset + 32 <= len(payload):
            length = int.from_bytes(payload[offset:offset + 32], "big")
            inner_ret = payload[offset + 32:offset + 32 + length]
        result["step_index"] = step_index
        legs = getattr(cand, "legs", []) or []
        if step_index is not None and 0 <= step_index < len(legs):
            leg = legs[step_index]
            result["step_venue"] = getattr(leg, "venue", "")
            result["step_pair"] = f"{getattr(leg, 'token_in', '')}->{getattr(leg, 'token_out', '')}"

    if len(inner_ret) < 4:
        result["raw_selector"] = "0x"
        return result

    inner_selector = "0x" + inner_ret[:4].hex()
    result["raw_selector"] = inner_selector
    if inner_selector == "0x34373fbc":
        result["category"] = "execution_context_revert"
        result["error_name"] = "E_AccountLiquidity()"
    elif inner_selector == "0x08c379a0":
        message = _decode_error_string(inner_ret)
        result["error_name"] = "Error(string)"
        result["message"] = message
        lowered = message.lower()
        if "min return" in lowered:
            result["category"] = "economic_min_return_revert"
        elif "deadline" in lowered or "expired" in lowered:
            result["category"] = "economic_deadline_revert"
        else:
            result["category"] = "standard_error_revert"
    return result


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Private-submit one multi-leg candidate for one target block.")
    p.add_argument("--candidate-jsonl", required=True)
    p.add_argument("--candidate-index", type=int, required=True)
    p.add_argument("--contract", default=os.environ.get("MULTILEG_CONTRACT_ADDRESS", ZERO_ADDR))
    p.add_argument("--profit-receiver", default=os.environ.get("MULTILEG_PROFIT_RECEIVER", ""))
    p.add_argument("--from", dest="from_addr", default=os.environ.get("MULTILEG_EXECUTOR_EOA", ""))
    p.add_argument("--private-key-env", default=os.environ.get("MULTILEG_PRIVATE_KEY_ENV", "AGG_PRIVATE_KEY"))
    p.add_argument("--rpc", default=os.environ.get("ETH_RPC_HTTP", ""))
    p.add_argument("--eth-price", type=float, default=_env_float("MULTILEG_ETH_PRICE", 3000.0))
    p.add_argument(
        "--min-profit-usdc",
        type=float,
        default=_env_float(
            "MULTILEG_MIN_PROFIT_USDC",
            _env_float("MULTILEG_ANCHORED_MARGIN_USDC", 5.0),
        ),
    )
    p.add_argument("--priority-fee-gwei", type=float, default=_env_float("MULTILEG_PRIORITY_FEE_GWEI", 0.0))
    p.add_argument("--gas-limit", type=int, default=_env_int("MULTILEG_TX_GAS_LIMIT", 0))
    p.add_argument("--fallback-gas-limit", type=int, default=_env_int("MULTILEG_FALLBACK_TX_GAS_LIMIT", 2_500_000))
    p.add_argument("--gas-multiplier", type=float, default=_env_float("MULTILEG_GAS_MULTIPLIER", 1.25))
    p.add_argument(
        "--strict-profit-gate",
        dest="strict_profit_gate",
        action="store_true",
        default=_env_bool("MULTILEG_STRICT_PROFIT_GATE", True),
        help="After first eth_call/estimate_gas, require gas + builder payment + margin in BalanceCheck.",
    )
    p.add_argument(
        "--no-strict-profit-gate",
        dest="strict_profit_gate",
        action="store_false",
        help="Disable the second eth_call BalanceCheck tightening pass.",
    )
    p.add_argument(
        "--strict-gas-cost-multiplier",
        type=float,
        default=_env_float("MULTILEG_STRICT_GAS_COST_MULTIPLIER", 1.0),
        help="Multiplier applied to estimated gas cost before adding it to minProfitDelta.",
    )
    p.add_argument(
        "--strict-profit-gate-mode",
        choices=("estimate", "candidate", "candidate_then_estimate"),
        default=os.environ.get("MULTILEG_STRICT_PROFIT_GATE_MODE", "estimate"),
        help=(
            "estimate: first eth_call/estimate_gas then tighten and re-simulate; "
            "candidate: tighten from detector gas/bribe/margin before the first eth_call; "
            "candidate_then_estimate: first eth_call with detector gas gate, then rebuild from "
            "base params and re-simulate with estimateGas-derived gate."
        ),
    )
    p.add_argument("--target-block", type=int, default=0)
    p.add_argument(
        "--nonce",
        type=int,
        default=-1,
        help="Force a transaction nonce. Used by same-nonce variant submitters.",
    )
    p.add_argument("--native-mode", choices=("offline", "live"), default=os.environ.get("MULTILEG_NATIVE_MODE", "live"))
    p.add_argument("--skip-bundle-sim", action="store_true")
    p.add_argument("--live-submit", action="store_true")
    p.add_argument(
        "--trace-missed",
        dest="trace_missed",
        action="store_true",
        default=_env_bool("MULTILEG_TRACE_MISSED_SUBMIT", True),
        help="After a missed live submit, asynchronously debug_traceCall target-1 and target.",
    )
    p.add_argument(
        "--no-trace-missed",
        dest="trace_missed",
        action="store_false",
        help="Disable async missed-submit debug_traceCall diagnostics.",
    )
    p.add_argument("--summary-json", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    summary: dict[str, Any] = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "candidate_jsonl": args.candidate_jsonl,
        "candidate_index": args.candidate_index,
        "live_submit_requested": bool(args.live_submit),
        "skip_bundle_sim": bool(args.skip_bundle_sim),
    }

    if not args.rpc:
        summary["status"] = "refused"
        summary["reason"] = "missing_rpc"
        _write_summary(args.summary_json, summary)
        logger.error("Missing RPC: set ETH_RPC_HTTP or --rpc")
        return 2

    if not args.contract or args.contract.lower() == ZERO_ADDR:
        summary["status"] = "refused"
        summary["reason"] = "missing_contract"
        _write_summary(args.summary_json, summary)
        logger.error("Missing deployed contract: set MULTILEG_CONTRACT_ADDRESS or --contract")
        return 2

    private_key = os.environ.get(args.private_key_env, "")
    if not private_key:
        summary["status"] = "refused"
        summary["reason"] = f"missing_private_key_env:{args.private_key_env}"
        _write_summary(args.summary_json, summary)
        logger.error("Missing signing key env %s", args.private_key_env)
        return 2

    signer = Account.from_key(private_key)
    signer_addr = Web3.to_checksum_address(signer.address)
    from_addr = Web3.to_checksum_address(args.from_addr or signer_addr)
    if from_addr != signer_addr:
        summary["status"] = "refused"
        summary["reason"] = "from_address_signer_mismatch"
        summary["from_addr"] = from_addr
        summary["signer_addr"] = signer_addr
        _write_summary(args.summary_json, summary)
        logger.error("Refusing: --from does not match signer address")
        return 2

    profit_receiver = Web3.to_checksum_address(args.profit_receiver or signer_addr)
    summary.update({
        "from_addr": from_addr,
        "profit_receiver": profit_receiver,
        "contract": Web3.to_checksum_address(args.contract),
    })

    cand = load_candidate_jsonl(args.candidate_jsonl, args.candidate_index)
    summary.update({
        "candidate_family": cand.family,
        "shape_id": cand.shape_id,
        "size_label": cand.size_label,
        "net_profit_usdc": cand.net_profit_usdc,
        "rejected": cand.rejected,
        "reject_reason": cand.reject_reason,
    })
    logger.info(
        "Loaded candidate family=%s shape=%s size=%s net=%.6f route=%s",
        cand.family,
        cand.shape_id,
        cand.size_label,
        cand.net_profit_usdc,
        cand.route_summary(),
    )

    native_client = None
    if args.native_mode == "live":
        from feeds.native_rfq import NativeRFQClient
        native_client = NativeRFQClient()

    try:
        candidate_eth_price = float(getattr(cand, "eth_price_usdc", 0.0) or 0.0)
        executor_eth_price = candidate_eth_price if candidate_eth_price > 0 else args.eth_price
        executor = MultiLegExecutor(
            contract_addr=args.contract,
            builders=default_builders(native_mode=args.native_mode, rfq_client=native_client),
            eth_price_usdc=executor_eth_price,
            min_profit_usdc=args.min_profit_usdc,
            rpc_url=args.rpc,
        )
        params = executor.build_params(cand, profit_receiver=profit_receiver)
        base_params = copy.deepcopy(params)
        summary.update({
            "steps": len(params.steps),
            "builder_payment_wei": params.builder_payment_wei,
            "max_builder_payment_wei": params.max_builder_payment_wei,
            "tx_value_wei": params.total_value_wei(),
            "required_target": params.required_target,
            "min_profit_usdc": args.min_profit_usdc,
            "strict_profit_gate": bool(args.strict_profit_gate),
            "strict_profit_gate_mode": args.strict_profit_gate_mode,
            "executor_eth_price_usdc": executor_eth_price,
        })

        if args.strict_profit_gate and args.strict_profit_gate_mode in {"candidate", "candidate_then_estimate"}:
            margin_usdc = max(
                float(args.min_profit_usdc),
                float(getattr(cand, "margin_usdc", 0.0) or 0.0),
            )
            planned_builder_payment_usdc = executor.wei_to_usdc(params.builder_payment_wei)
            strict_min_profit_usdc = (
                max(0.0, float(getattr(cand, "gas_cost_usdc", 0.0) or 0.0))
                + planned_builder_payment_usdc
                + margin_usdc
            )
            gate_info = executor.enforce_min_profit_delta_usdc(
                params,
                cand,
                strict_min_profit_usdc,
            )
            summary["strict_profit_gate_detail"] = {
                **gate_info,
                "source": "candidate",
                "candidate_gas_units": int(getattr(cand, "gas_units", 0) or 0),
                "candidate_gas_cost_usdc": float(getattr(cand, "gas_cost_usdc", 0.0) or 0.0),
                "candidate_base_fee_gwei": float(getattr(cand, "base_fee_gwei", 0.0) or 0.0),
                "candidate_priority_fee_usdc": float(getattr(cand, "priority_fee_usdc", 0.0) or 0.0),
                "candidate_gas_model_source": getattr(cand, "gas_model_source", ""),
                "planned_builder_payment_usdc": planned_builder_payment_usdc,
                "margin_usdc": margin_usdc,
                "strict_min_profit_usdc": strict_min_profit_usdc,
            }
            if args.strict_profit_gate_mode == "candidate_then_estimate":
                summary["candidate_pre_gate_detail"] = summary["strict_profit_gate_detail"]
                summary["strict_profit_gate_detail"] = {
                    "pending": "estimateGas pass after candidate pre-gate eth_call",
                }
            summary["tx_value_wei"] = params.total_value_wei()
            summary["builder_payment_wei"] = params.builder_payment_wei
            summary["max_builder_payment_wei"] = params.max_builder_payment_wei

        sim = executor.simulate(params, from_addr=from_addr)
        summary["initial_eth_call"] = sim
        summary["eth_call"] = sim
        if not sim.get("ok"):
            summary["status"] = "refused"
            summary["reason"] = "eth_call_failed"
            summary["eth_call_revert_classification"] = _classify_eth_call_revert(
                sim.get("revert"),
                cand,
            )
            _write_summary(args.summary_json, summary)
            logger.error("Final eth_call failed: %s", sim.get("revert"))
            return 3

        fb = FlashbotsClient(private_key=private_key)
        w3 = fb.w3
        target_block = args.target_block or int(w3.eth.block_number) + 1
        gas_params = fb.get_gas_params(args.priority_fee_gwei)

        if args.strict_profit_gate and args.strict_profit_gate_mode in {"estimate", "candidate_then_estimate"}:
            estimate = int(sim.get("gas_estimate") or 0)
            if estimate <= 0:
                summary["status"] = "refused"
                summary["reason"] = "strict_profit_gate_missing_gas_estimate"
                _write_summary(args.summary_json, summary)
                logger.error("Strict profit gate requires a positive gas_estimate")
                return 3
            if args.strict_profit_gate_mode == "candidate_then_estimate":
                params = copy.deepcopy(base_params)
            gas_cost_usdc = _gas_cost_usdc(
                gas_estimate=estimate,
                gas_params=gas_params,
                eth_price_usdc=executor_eth_price,
                multiplier=args.strict_gas_cost_multiplier,
            )
            planned_builder_payment_usdc = executor.wei_to_usdc(params.builder_payment_wei)
            margin_usdc = max(
                float(args.min_profit_usdc),
                float(getattr(cand, "margin_usdc", 0.0) or 0.0),
            )
            strict_min_profit_usdc = gas_cost_usdc + planned_builder_payment_usdc + margin_usdc
            gate_info = executor.enforce_min_profit_delta_usdc(
                params,
                cand,
                strict_min_profit_usdc,
            )
            summary["strict_profit_gate_detail"] = {
                **gate_info,
                "source": (
                    "estimate_after_candidate_pre_gate"
                    if args.strict_profit_gate_mode == "candidate_then_estimate"
                    else "estimate"
                ),
                "initial_gas_estimate": estimate,
                "effective_gas_price_wei": _effective_gas_price_wei(gas_params),
                "gas_cost_usdc": gas_cost_usdc,
                "eth_price_usdc": executor_eth_price,
                "strict_gas_cost_multiplier": args.strict_gas_cost_multiplier,
                "planned_builder_payment_usdc": planned_builder_payment_usdc,
                "margin_usdc": margin_usdc,
                "strict_min_profit_usdc": strict_min_profit_usdc,
            }
            strict_sim = executor.simulate(params, from_addr=from_addr)
            summary["strict_eth_call"] = strict_sim
            summary["eth_call"] = strict_sim
            if not strict_sim.get("ok"):
                summary["status"] = "refused"
                summary["reason"] = "strict_eth_call_failed"
                summary["eth_call_revert_classification"] = _classify_eth_call_revert(
                    strict_sim.get("revert"),
                    cand,
                )
                _write_summary(args.summary_json, summary)
                logger.error("Strict eth_call failed: %s", strict_sim.get("revert"))
                return 3
            sim = strict_sim
            summary["tx_value_wei"] = params.total_value_wei()
            summary["builder_payment_wei"] = params.builder_payment_wei
            summary["max_builder_payment_wei"] = params.max_builder_payment_wei

        gas_limit = args.gas_limit
        if gas_limit <= 0:
            estimate = int(sim.get("gas_estimate") or 0)
            gas_limit = int(estimate * args.gas_multiplier) if estimate > 0 else args.fallback_gas_limit
            gas_limit = max(gas_limit, args.fallback_gas_limit)

        if args.nonce >= 0:
            nonce = int(args.nonce)
            nonce_source = "arg"
        else:
            nonce = int(w3.eth.get_transaction_count(from_addr, "pending"))
            nonce_source = "pending"
        tx = executor.build_transaction(
            params,
            from_addr=from_addr,
            nonce=nonce,
            gas_limit=gas_limit,
            gas_params=gas_params,
            chain_id=int(w3.eth.chain_id),
        )
        raw_tx = fb.sign_transaction(tx)
        tx_hash = Web3.keccak(raw_tx).hex()
        summary.update({
            "status": "built",
            "target_block": target_block,
            "nonce": nonce,
            "nonce_source": nonce_source,
            "gas_limit": gas_limit,
            "max_fee_per_gas": gas_params.get("maxFeePerGas"),
            "max_priority_fee_per_gas": gas_params.get("maxPriorityFeePerGas"),
            "tx_hash": tx_hash,
        })

        if not args.skip_bundle_sim:
            try:
                bundle_sim = asyncio.run(fb.simulate_bundle_async([raw_tx], target_block=target_block))
                summary["bundle_sim"] = bundle_sim
                logger.info("Bundle simulation OK target=%s relay=%s", target_block, bundle_sim.get("_relay"))
            except Exception as exc:
                summary["status"] = "refused"
                summary["reason"] = "bundle_sim_failed"
                summary["bundle_sim_error"] = str(exc)
                _write_summary(args.summary_json, summary)
                logger.error("Bundle simulation failed: %s", exc)
                return 3

        if not args.live_submit:
            summary["status"] = "dry_run"
            summary["submitted"] = False
            summary["reason"] = "no_live_submit_flag"
            _write_summary(args.summary_json, summary)
            logger.info("DRY-RUN: tx built and final eth_call passed; no bundle submitted.")
            return 0

        if os.environ.get("MULTILEG_I_UNDERSTAND_LIVE", "0") != "1":
            summary["status"] = "refused"
            summary["submitted"] = False
            summary["reason"] = "missing_MULTILEG_I_UNDERSTAND_LIVE"
            _write_summary(args.summary_json, summary)
            logger.error("Refusing live submit: set MULTILEG_I_UNDERSTAND_LIVE=1")
            return 2
        if os.environ.get("MULTILEG_ENABLE_PRIVATE_SUBMIT", "0") != "1":
            summary["status"] = "refused"
            summary["submitted"] = False
            summary["reason"] = "missing_MULTILEG_ENABLE_PRIVATE_SUBMIT"
            _write_summary(args.summary_json, summary)
            logger.error("Refusing live submit: set MULTILEG_ENABLE_PRIVATE_SUBMIT=1")
            return 2

        logger.info("Submitting one-block private bundle target=%s tx=%s", target_block, tx_hash)
        submit_detail = asyncio.run(fb.send_bundle_once_detailed_and_wait([raw_tx], target_block))
        included = bool(submit_detail.get("included"))
        summary["status"] = "included" if included else "missed"
        summary["submitted"] = True
        summary["included"] = included
        summary["private_submit"] = submit_detail
        if not included and args.trace_missed:
            try:
                summary["missed_trace"] = _schedule_missed_trace(args, summary, tx, cand, params)
                logger.info(
                    "Scheduled missed-submit trace target=%s result=%s",
                    target_block,
                    summary["missed_trace"].get("result_json"),
                )
            except Exception as exc:
                summary["missed_trace"] = {"scheduled": False, "error": str(exc)}
                logger.warning("Failed to schedule missed-submit trace: %s", exc)
        _write_summary(args.summary_json, summary)
        return 0 if included else 4
    except NotExecutable as exc:
        summary["status"] = "refused"
        summary["reason"] = f"not_executable:{exc}"
        _write_summary(args.summary_json, summary)
        logger.error("Candidate is not executable: %s", exc)
        return 2
    finally:
        if native_client is not None:
            _run_async(native_client.close())


if __name__ == "__main__":
    raise SystemExit(main())
