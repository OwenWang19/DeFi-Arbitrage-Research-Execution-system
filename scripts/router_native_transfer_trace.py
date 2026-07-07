#!/usr/bin/env python3
"""
Trace Native router token movement for saved callback router bundles.

Given a diagnostics/router_bundles/*.json file, this runs debug_traceCall for
candidate txs and compares:
  - expected WETH from firm quote / router calldata
  - actual WETH transfer calls into the callback router contract
  - optional expected quote-token input vs quote transfer calls from the contract
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from web3 import Web3

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import ETH_RPC_HTTP, WETH_ADDRESS
from executor.callback_router_executor import ROUTER_CALLBACK_ARB_ABI


TRANSFER_SELECTOR = "0xa9059cbb"
TRANSFER_FROM_SELECTOR = "0x23b872dd"


def _addr(value: str | None) -> str:
    if not value:
        return ""
    value = str(value)
    return Web3.to_checksum_address(value) if Web3.is_address(value) else value.lower()


def _addr_from_word(word: str) -> str:
    return Web3.to_checksum_address("0x" + word[-40:])


def _parse_int(value: Any) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    return int(value)


def _decode_transfer_input(data: str) -> dict | None:
    if not data or data == "0x":
        return None
    data = data.lower()
    body = data[10:]
    if data.startswith(TRANSFER_SELECTOR) and len(body) >= 128:
        return {
            "kind": "transfer",
            "to": _addr_from_word(body[:64]),
            "amount": int(body[64:128], 16),
        }
    if data.startswith(TRANSFER_FROM_SELECTOR) and len(body) >= 192:
        return {
            "kind": "transferFrom",
            "from": _addr_from_word(body[:64]),
            "to": _addr_from_word(body[64:128]),
            "amount": int(body[128:192], 16),
        }
    return None


def _node_input(node: dict) -> str:
    return str(node.get("input") or node.get("data") or "")


def _walk_transfers(node: dict, native_routers: set[str], ancestors: list[str] | None = None) -> list[dict]:
    if ancestors is None:
        ancestors = []
    if not isinstance(node, dict):
        return []
    node_from = _addr(node.get("from"))
    node_to = _addr(node.get("to"))
    next_ancestors = ancestors + ([node_to] if node_to else [])
    transfers: list[dict] = []

    decoded = _decode_transfer_input(_node_input(node))
    if decoded:
        native_ancestor = ""
        for addr in reversed(ancestors):
            if addr in native_routers:
                native_ancestor = addr
                break
        item = {
            "token": node_to,
            "caller": node_from,
            "native_router_ancestor": native_ancestor,
            "kind": decoded["kind"],
            "amount": decoded["amount"],
        }
        if decoded["kind"] == "transfer":
            item["from"] = node_from
            item["to"] = decoded["to"]
        else:
            item["from"] = decoded["from"]
            item["to"] = decoded["to"]
        transfers.append(item)

    for child in node.get("calls") or []:
        transfers.extend(_walk_transfers(child, native_routers, next_ancestors))
    return transfers


def _decode_router_params(w3: Web3, tx: dict) -> dict:
    contract = w3.eth.contract(address=_addr(tx["to"]), abi=ROUTER_CALLBACK_ARB_ABI)
    _, decoded = contract.decode_function_input(tx["data"])
    params = decoded.get("p") if isinstance(decoded, dict) else decoded[0]
    if isinstance(params, dict):
        quote_token = _addr(params["quoteToken"])
        legs_raw = params["legs"]
        min_profit = int(params["minProfit"])
        deadline = int(params["deadline"])
        coinbase_bribe_wei = int(params["coinbaseBribeWei"])
    else:
        quote_token = _addr(params[0])
        legs_raw = params[1]
        min_profit = int(params[2])
        deadline = int(params[3])
        coinbase_bribe_wei = int(params[4])

    legs = []
    for idx, leg in enumerate(legs_raw):
        if isinstance(leg, dict):
            pool = leg["pool"]
            zero_for_one = leg["zeroForOne"]
            amount_specified = leg["amountSpecified"]
            native_router = leg["nativeRouter"]
            native_value = leg["nativeValue"]
        else:
            pool = leg[0]
            zero_for_one = leg[1]
            amount_specified = leg[2]
            native_router = leg[4]
            native_value = leg[6]
        legs.append(
            {
                "index": idx,
                "pool": _addr(pool),
                "zero_for_one": bool(zero_for_one),
                "amount_specified_raw": int(amount_specified),
                "expected_weth_out_raw": abs(int(amount_specified)),
                "native_router": _addr(native_router),
                "native_value": int(native_value),
            }
        )
    return {
        "quote_token": quote_token,
        "legs": legs,
        "min_profit": min_profit,
        "deadline": deadline,
        "coinbase_bribe_wei": coinbase_bribe_wei,
    }


def _candidate_firm_legs(candidate: dict) -> list[dict]:
    out = []
    for item in candidate.get("firm_quote_legs") or []:
        fq = item.get("firm_quote") or {}
        out.append(
            {
                "index": item.get("index"),
                "pool_name": item.get("pool_name"),
                "pool_address": _addr(item.get("pool_address")),
                "expected_quote_in_raw": _parse_int(fq.get("amount_in_raw")),
                "expected_weth_out_raw": _parse_int(fq.get("amount_out_raw")),
                "native_router": _addr(fq.get("router")),
                "calldata_hash": fq.get("calldata_hash", ""),
                "expiry": fq.get("expiry", 0),
                "fetched_at": fq.get("fetched_at", 0),
            }
        )
    return out


def _make_call_tx(tx: dict) -> dict:
    call_tx = {
        "from": tx.get("from"),
        "to": tx.get("to"),
        "data": tx.get("data", "0x"),
        "value": hex(_parse_int(tx.get("value", 0))),
        "gas": hex(_parse_int(tx.get("gas", 900000))),
    }
    if tx.get("maxFeePerGas") is not None:
        call_tx["maxFeePerGas"] = hex(_parse_int(tx["maxFeePerGas"]))
    if tx.get("maxPriorityFeePerGas") is not None:
        call_tx["maxPriorityFeePerGas"] = hex(_parse_int(tx["maxPriorityFeePerGas"]))
    return call_tx


def _trace_call(w3: Web3, tx: dict, block_number: int) -> dict:
    response = w3.provider.make_request(
        "debug_traceCall",
        [
            _make_call_tx(tx),
            hex(block_number),
            {"tracer": "callTracer"},
        ],
    )
    if response.get("error"):
        raise RuntimeError(response["error"])
    return response.get("result", {})


def _summarize_trace(
    trace: dict,
    decoded: dict,
    candidate: dict,
    tx_hash: str,
    block_number: int,
    contract_addr: str,
) -> dict:
    native_routers = {_addr(leg["native_router"]) for leg in decoded["legs"]}
    transfers = _walk_transfers(trace, native_routers)
    quote_token = _addr(decoded["quote_token"])
    weth = _addr(WETH_ADDRESS)
    contract_addr = _addr(contract_addr)

    weth_in = [
        t for t in transfers
        if t["token"] == weth and t["to"] == contract_addr and t["amount"] > 0
    ]
    quote_out = [
        t for t in transfers
        if t["token"] == quote_token and t["from"] == contract_addr and t["amount"] > 0
    ]

    by_native_router: dict[str, dict] = defaultdict(lambda: {"weth_to_contract_raw": 0, "quote_from_contract_raw": 0})
    for t in weth_in:
        by_native_router[t.get("native_router_ancestor") or ""][
            "weth_to_contract_raw"
        ] += t["amount"]
    for t in quote_out:
        by_native_router[t.get("native_router_ancestor") or ""][
            "quote_from_contract_raw"
        ] += t["amount"]

    calldata_expected_weth = sum(leg["expected_weth_out_raw"] for leg in decoded["legs"])
    firm_legs = _candidate_firm_legs(candidate)
    firm_expected_weth = sum(leg["expected_weth_out_raw"] for leg in firm_legs)
    firm_expected_quote = sum(leg["expected_quote_in_raw"] for leg in firm_legs)
    actual_weth = sum(t["amount"] for t in weth_in)
    actual_quote = sum(t["amount"] for t in quote_out)

    expected_weth = firm_expected_weth or calldata_expected_weth
    return {
        "tx_hash": tx_hash,
        "block_number": block_number,
        "trace_error": trace.get("error", ""),
        "quote_token": quote_token,
        "contract": contract_addr,
        "expected": {
            "weth_out_raw_from_firm_quote": firm_expected_weth,
            "weth_out_raw_from_calldata": calldata_expected_weth,
            "quote_in_raw_from_firm_quote": firm_expected_quote,
            "coinbase_bribe_wei": decoded["coinbase_bribe_wei"],
        },
        "actual": {
            "weth_to_contract_raw": actual_weth,
            "quote_from_contract_raw": actual_quote,
            "weth_transfer_count": len(weth_in),
            "quote_transfer_count": len(quote_out),
        },
        "comparison": {
            "expected_weth_raw": expected_weth,
            "actual_weth_raw": actual_weth,
            "weth_delta_raw": actual_weth - expected_weth,
            "weth_matched": bool(expected_weth and actual_weth == expected_weth),
            "expected_quote_raw": firm_expected_quote,
            "actual_quote_raw": actual_quote,
            "quote_delta_raw": actual_quote - firm_expected_quote if firm_expected_quote else None,
            "quote_matched": (
                actual_quote == firm_expected_quote if firm_expected_quote else None
            ),
        },
        "decoded_legs": decoded["legs"],
        "firm_quote_legs": firm_legs,
        "by_native_router": dict(by_native_router),
        "transfers": transfers,
    }


def _block_numbers(spec: str, target_block: int) -> list[int]:
    out = []
    for part in spec.split(","):
        item = part.strip().lower()
        if not item:
            continue
        if item == "target":
            out.append(target_block)
        elif item == "target-1":
            out.append(target_block - 1)
        elif item == "target+1":
            out.append(target_block + 1)
        else:
            out.append(int(item, 0))
    return list(dict.fromkeys(out))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True, help="diagnostics/router_bundles/*.json path")
    parser.add_argument("--tx-hash", action="append", default=[], help="limit to one or more tx hashes")
    parser.add_argument(
        "--blocks",
        default="target-1,target,target+1",
        help="comma list: target-1,target,target+1 or explicit block numbers",
    )
    parser.add_argument("--out-dir", default="diagnostics/router_native_transfer_traces")
    parser.add_argument("--print-transfers", action="store_true")
    args = parser.parse_args()

    raw_path = Path(args.raw)
    payload = json.loads(raw_path.read_text())
    target_block = int(payload["target_block"])
    wanted = {h.lower() for h in args.tx_hash}
    blocks = _block_numbers(args.blocks, target_block)

    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
    results = []
    for idx, candidate in enumerate(payload.get("candidates") or []):
        tx = candidate.get("tx") or {}
        tx_hash = ""
        if idx < len(payload.get("tx_hashes") or []):
            tx_hash = payload["tx_hashes"][idx]
        if not tx_hash:
            tx_hash = Web3.keccak(hexstr=tx.get("data", "0x")).hex()
        if wanted and tx_hash.lower() not in wanted:
            continue
        decoded = _decode_router_params(w3, tx)
        for block_number in blocks:
            try:
                trace = _trace_call(w3, tx, block_number)
                summary = _summarize_trace(
                    trace,
                    decoded,
                    candidate,
                    tx_hash,
                    block_number,
                    tx.get("to", ""),
                )
            except Exception as exc:
                summary = {
                    "tx_hash": tx_hash,
                    "block_number": block_number,
                    "error": str(exc),
                }
            results.append(summary)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"native_transfer_trace_{target_block}_{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "raw_path": str(raw_path),
                "target_block": target_block,
                "blocks": blocks,
                "results": results,
            },
            indent=2,
            sort_keys=True,
            default=str,
        )
    )

    for result in results:
        if "error" in result:
            print(f"{result['tx_hash']} block={result['block_number']} ERROR {result['error']}")
            continue
        cmp = result["comparison"]
        print(
            f"{result['tx_hash']} block={result['block_number']} "
            f"WETH expected={cmp['expected_weth_raw']} actual={cmp['actual_weth_raw']} "
            f"delta={cmp['weth_delta_raw']} matched={cmp['weth_matched']} "
            f"quote_expected={cmp['expected_quote_raw']} quote_actual={cmp['actual_quote_raw']} "
            f"quote_matched={cmp['quote_matched']}"
        )
        if args.print_transfers:
            for transfer in result["transfers"]:
                print("  transfer", json.dumps(transfer, sort_keys=True))
    print(f"saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
