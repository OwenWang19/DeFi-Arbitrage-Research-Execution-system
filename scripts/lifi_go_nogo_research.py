#!/usr/bin/env python3
"""
Read-only LI.FI go/no-go research helpers for the multi-leg Native strategy.

This script never signs, submits, or touches live processes. It uses RPC
receipts/debug traces plus optional aggregator HTTP quotes to produce local
diagnostics for the LI.FI-vs-OKX question.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from eth_utils import event_signature_to_log_topic
from web3 import Web3

from feeds.okx_client import OKXClient

getcontext().prec = 50


TOKENS = {
    "USDC": {
        "address": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        "decimals": 6,
    },
    "USDT": {
        "address": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
        "decimals": 6,
    },
    "DAI": {
        "address": "0x6B175474E89094C44Da98b954EedeAC495271d0F",
        "decimals": 18,
    },
    "WETH": {
        "address": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
        "decimals": 18,
    },
}
ADDR_TO_TOKEN = {v["address"].lower(): k for k, v in TOKENS.items()}

ADDR_LABELS = {
    "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb": "Morpho Blue",
    "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae": "LI.FI Diamond",
    "0xdec408c7e44309cdcc21ac6c18c965906d8def385": "OKX LitePSMAdapter",
    "0x28b1dc1a5e3699a428bc51d234dfab7c9cb2a183": "OKX DexRouter",
    "0x5e1f62dac767b0491e3ce72469c217365d5b48cc": "OKX Aggregator",
    "0x40aa958dd87fc8305b97f2ba922cddca374bcd7f": "OKX TokenApprove",
    "0xa540ec8c73322200d68e1b86c471a5c850854f22": "Native Router V3",
    "0x8a2ddc0461fcf96f81a05529bed540d4f1eb2a00": "Native Router V4",
    "0xe3d41d19564922c9952f692c5dd0563030f5f2ef": "Native CreditVault",
    "0x4838b106fc9647bdf1e7877bf73ce8b0bad5f97": "Titan Builder",
    "0xdadbd080178819f2319190d340ce9a924f783711": "BuilderNet",
    "0xf6e72db5454dd049d0788e411b06cfaf16853042": "LitePSM USDC",
    "0x37305b1cd40574e4c5ce33f8e8306be057fd7341": "Sky PSM",
}

TRANSFER_TOPIC = "0x" + event_signature_to_log_topic("Transfer(address,address,uint256)").hex().lower()


@dataclass
class Transfer:
    idx: int
    token: str
    token_address: str
    src: str
    dst: str
    raw: int
    amount: str


@dataclass
class TxFacts:
    tx: str
    block: int
    tx_from: str
    tx_to: str
    status: int
    gas_used: int
    priority_fee_wei: int
    priority_fee_eth: str
    named_token_deltas: dict[str, dict[str, str]]
    named_transfers: list[dict[str, Any]]
    eth_value_calls: list[dict[str, Any]]
    call_counts: dict[str, int]
    lifi_transfers: list[dict[str, Any]]
    okx_transfers: list[dict[str, Any]]
    native_transfers: list[dict[str, Any]]
    morpho_transfers: list[dict[str, Any]]


def load_env() -> str:
    load_dotenv()
    rpc = os.environ.get("ETH_RPC_HTTP", "")
    if not rpc:
        raise SystemExit("ETH_RPC_HTTP missing")
    return rpc


def rpc_call(rpc: str, method: str, params: list[Any]) -> Any:
    resp = requests.post(
        rpc,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"{method} error: {data['error']}")
    return data["result"]


def label(addr: str) -> str:
    a = (addr or "").lower()
    return ADDR_LABELS.get(a, addr)


def short(addr: str) -> str:
    if not addr:
        return ""
    lbl = label(addr)
    if lbl != addr:
        return lbl
    return f"{addr[:10]}...{addr[-6:]}"


def human(symbol: str, raw: int) -> Decimal:
    return Decimal(raw) / (Decimal(10) ** TOKENS[symbol]["decimals"])


def intish(value: Any) -> int:
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    return int(value)


def fmt_dec(value: Decimal, places: int = 8) -> str:
    q = Decimal(10) ** -places
    return str(value.quantize(q).normalize())


def decode_transfer(log: dict[str, Any]) -> Transfer | None:
    token_addr = Web3.to_checksum_address(log["address"])
    symbol = ADDR_TO_TOKEN.get(token_addr.lower())
    if not symbol:
        return None
    topics = log["topics"]
    if not topics or str(topics[0]).lower() != TRANSFER_TOPIC:
        return None
    if len(topics) < 3:
        return None
    src = Web3.to_checksum_address("0x" + topics[1][-40:])
    dst = Web3.to_checksum_address("0x" + topics[2][-40:])
    raw = intish(log["data"])
    return Transfer(
        idx=intish(log["logIndex"]),
        token=symbol,
        token_address=token_addr,
        src=src,
        dst=dst,
        raw=raw,
        amount=fmt_dec(human(symbol, raw), 12),
    )


def flatten_calls(call: dict[str, Any], out: list[dict[str, Any]]) -> None:
    out.append(call)
    for child in call.get("calls") or []:
        flatten_calls(child, out)


def analyze_tx(rpc: str, tx_hash: str) -> TxFacts:
    w3 = Web3(Web3.HTTPProvider(rpc))
    tx = w3.eth.get_transaction(tx_hash)
    receipt = w3.eth.get_transaction_receipt(tx_hash)
    block = w3.eth.get_block(receipt.blockNumber)
    base_fee = int(block.get("baseFeePerGas") or 0)
    gas_price = int(tx.get("gasPrice") or 0)
    priority_fee = max(0, gas_price - base_fee)
    trace = rpc_call(
        rpc,
        "debug_traceTransaction",
        [tx_hash, {"tracer": "callTracer", "timeout": "60s"}],
    )
    calls: list[dict[str, Any]] = []
    flatten_calls(trace, calls)
    transfers: list[Transfer] = []
    for raw_log in receipt.logs:
        log = json.loads(Web3.to_json(raw_log))
        t = decode_transfer(log)
        if t:
            transfers.append(t)
    transfers.sort(key=lambda x: x.idx)

    named_keys = {
        k for k, v in ADDR_LABELS.items()
        if any(word in v for word in ("LI.FI", "OKX", "Native", "Morpho", "PSM", "Builder"))
    }
    named_keys.add(tx["to"].lower())
    named_keys.add(tx["from"].lower())

    deltas: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    named_transfers: list[dict[str, Any]] = []
    for t in transfers:
        deltas[t.src.lower()][t.token] -= t.raw
        deltas[t.dst.lower()][t.token] += t.raw
        if t.src.lower() in named_keys or t.dst.lower() in named_keys:
            named_transfers.append({
                "idx": t.idx,
                "token": t.token,
                "amount": t.amount,
                "from": short(t.src),
                "to": short(t.dst),
                "from_addr": t.src,
                "to_addr": t.dst,
            })

    named_token_deltas: dict[str, dict[str, str]] = {}
    for addr, by_token in deltas.items():
        if addr in named_keys:
            named_token_deltas[short(Web3.to_checksum_address(addr))] = {
                token: fmt_dec(human(token, raw), 12)
                for token, raw in by_token.items()
                if raw
            }

    eth_value_calls = []
    call_counts: Counter[str] = Counter()
    for c in calls:
        to = (c.get("to") or "").lower()
        if to:
            call_counts[short(to)] += 1
        value = int(c.get("value") or "0x0", 16) if isinstance(c.get("value"), str) else int(c.get("value") or 0)
        if value:
            eth_value_calls.append({
                "from": short(c.get("from", "")),
                "to": short(c.get("to", "")),
                "from_addr": c.get("from"),
                "to_addr": c.get("to"),
                "eth": fmt_dec(Decimal(value) / Decimal(10**18), 18),
                "type": c.get("type"),
            })

    def involved(prefixes: tuple[str, ...]) -> list[dict[str, Any]]:
        out = []
        for t in named_transfers:
            hay = (t["from"] + " " + t["to"]).lower()
            if any(p.lower() in hay for p in prefixes):
                out.append(t)
        return out

    return TxFacts(
        tx=tx_hash,
        block=receipt.blockNumber,
        tx_from=Web3.to_checksum_address(tx["from"]),
        tx_to=Web3.to_checksum_address(tx["to"]),
        status=receipt.status,
        gas_used=receipt.gasUsed,
        priority_fee_wei=priority_fee,
        priority_fee_eth=fmt_dec(Decimal(priority_fee * receipt.gasUsed) / Decimal(10**18), 18),
        named_token_deltas=named_token_deltas,
        named_transfers=named_transfers,
        eth_value_calls=eth_value_calls,
        call_counts=dict(call_counts.most_common(30)),
        lifi_transfers=involved(("LI.FI",)),
        okx_transfers=involved(("OKX",)),
        native_transfers=involved(("Native",)),
        morpho_transfers=involved(("Morpho",)),
    )


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


async def compare_all_current_okx(facts: list[TxFacts], *, taker: str) -> list[dict[str, Any]]:
    nested = await asyncio.gather(*(compare_lifi_leg_with_current_okx(f, taker=taker) for f in facts))
    return [item for sub in nested for item in sub]


async def compare_lifi_leg_with_current_okx(
    facts: TxFacts,
    *,
    taker: str,
) -> list[dict[str, Any]]:
    """Best-effort current-state OKX comparison for LI.FI in/out legs.

    OKX does not expose historical target-block quotes through our existing
    client. The output is deliberately marked current_state, not same-block
    evidence.
    """
    comparisons = []
    client = OKXClient()
    try:
        bot = facts.tx_to.lower()
        lifi_inputs = [
            t for t in facts.lifi_transfers
            if t["to"] == "LI.FI Diamond" and t["from_addr"].lower() == bot
        ]
        lifi_outputs = [
            t for t in facts.lifi_transfers
            if t["from"] == "LI.FI Diamond" and t["to_addr"].lower() == bot
        ]
        for t in lifi_inputs:
            # Treat the bot -> LI.FI transfer as exact input and the next
            # LI.FI -> bot transfer as the final output of that LI.FI leg.
            outs = [o for o in lifi_outputs if int(o["idx"]) > int(t["idx"])]
            if not outs:
                continue
            out = outs[-1]
            token_in = t["token"]
            token_out = out["token"]
            amount_raw = int(Decimal(t["amount"]) * (Decimal(10) ** TOKENS[token_in]["decimals"]))
            try:
                quote = await client.quote_exact_in(
                    TOKENS[token_in]["address"],
                    TOKENS[token_out]["address"],
                    amount_raw,
                    taker=taker,
                )
                okx_out_raw = quote.dst_amount_raw
                lifi_out_raw = int(Decimal(out["amount"]) * (Decimal(10) ** TOKENS[token_out]["decimals"]))
                bps = None
                if lifi_out_raw:
                    bps = (Decimal(okx_out_raw - lifi_out_raw) / Decimal(lifi_out_raw) * Decimal(10000))
                comparisons.append({
                    "tx": facts.tx,
                    "block": facts.block,
                    "scope": "current_state_not_target_block",
                    "token_in": token_in,
                    "token_out": token_out,
                    "amount_in": t["amount"],
                    "lifi_amount_out": out["amount"],
                    "okx_current_amount_out": fmt_dec(human(token_out, okx_out_raw), 12),
                    "okx_minus_lifi_bps": str(bps.quantize(Decimal("0.0001"))) if bps is not None else None,
                    "okx_protocols": quote.protocols,
                    "unsupported_reason": quote.unsupported_reason,
                })
            except Exception as exc:
                comparisons.append({
                    "tx": facts.tx,
                    "block": facts.block,
                    "scope": "current_state_not_target_block",
                    "token_in": token_in,
                    "token_out": token_out,
                    "amount_in": t["amount"],
                    "error": str(exc)[:500],
                })
    finally:
        await client.close()
    return comparisons


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tx", action="append", required=True)
    parser.add_argument("--out", default="diagnostics/lifi_go_nogo_research.json")
    parser.add_argument("--current-okx-compare", action="store_true")
    parser.add_argument("--taker", default=os.environ.get("MULTILEG_CONTRACT_ADDRESS", ""))
    args = parser.parse_args()

    rpc = load_env()
    facts = [analyze_tx(rpc, tx) for tx in args.tx]
    out: dict[str, Any] = {
        "generated_at": int(time.time()),
        "transactions": [asdict(f) for f in facts],
        "notes": [
            "debug_traceTransaction callTracer and receipts only; no signing or live submit.",
            "OKX same-target-block historical quotes are not available through the current OKX client/API.",
        ],
    }
    if args.current_okx_compare:
        if not args.taker:
            raise SystemExit("--taker or MULTILEG_CONTRACT_ADDRESS required for OKX comparison")
        out["okx_current_state_comparisons"] = asyncio.run(compare_all_current_okx(facts, taker=args.taker))
    write_json(Path(args.out), out)
    print(args.out)
    for f in facts:
        print(f"\nTX {f.tx} block={f.block} to={short(f.tx_to)} gas={f.gas_used} priorityFeeETH={f.priority_fee_eth}")
        print("ETH value calls:", f.eth_value_calls[:8])
        print("Named deltas:", json.dumps(f.named_token_deltas, indent=2, sort_keys=True))
        print("LI.FI transfers:")
        for t in f.lifi_transfers:
            print(" ", t)
        print("OKX transfers:")
        for t in f.okx_transfers[:20]:
            print(" ", t)
        print("Native transfers:")
        for t in f.native_transfers[:20]:
            print(" ", t)
        print("Morpho transfers:")
        for t in f.morpho_transfers[:20]:
            print(" ", t)
    if "okx_current_state_comparisons" in out:
        print("\nCurrent-state OKX comparisons (not target-block):")
        for c in out["okx_current_state_comparisons"]:
            print(json.dumps(c, default=str)[:1000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
