#!/usr/bin/env python3
"""
Read-only LI.FI shadow probe for recent multi-leg Native-first candidates.

It samples saved detector JSONL candidates, replaces the OKX final aggregator
leg with a current-state LI.FI quote, and reports whether LI.FI would have
turned an OKX non-positive candidate into a positive candidate under the same
detector economics. It never signs, submits, or touches live processes.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

getcontext().prec = 50

USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
DENIED_NAME_PARTS = ("euler", "native")


def dec(raw: int, decimals: int) -> Decimal:
    return Decimal(raw) / (Decimal(10) ** decimals)


def fmt(value: Decimal, places: int = 8) -> str:
    return str(value.quantize(Decimal(10) ** -places).normalize())


def intish(value: Any) -> int:
    if isinstance(value, str):
        return int(value, 16) if value.startswith("0x") else int(value)
    return int(value)


def latest_candidate_files(limit: int) -> list[Path]:
    root = Path("diagnostics")
    rows: list[tuple[float, Path]] = []
    for ent in os.scandir(root):
        if not ent.is_file():
            continue
        name = ent.name
        if (
            name.startswith("multileg_hot_block_")
            and "_NU_" in name
            and name.endswith(".jsonl")
        ):
            rows.append((ent.stat().st_mtime, root / name))
    rows.sort(reverse=True)
    return [p for _, p in rows[:limit]]


def load_candidate(path: Path) -> dict[str, Any] | None:
    try:
        line = path.read_text().splitlines()[0]
    except Exception:
        return None
    try:
        cand = json.loads(line)
    except json.JSONDecodeError:
        return None
    if cand.get("shape_id") != "NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC":
        return None
    return cand


def final_agg_leg(cand: dict[str, Any]) -> dict[str, Any] | None:
    for leg in cand.get("legs") or []:
        if leg.get("venue") == "DexAggregator" and leg.get("in") == "WETH" and leg.get("out") == "USDC":
            return leg
    return None


def lifi_quote(
    *,
    amount_raw: int,
    taker: str,
    slippage: Decimal,
    deny_okx: bool,
    timeout_s: float,
) -> dict[str, Any]:
    params = {
        "fromChain": "1",
        "toChain": "1",
        "fromToken": WETH,
        "toToken": USDC,
        "fromAmount": str(amount_raw),
        "fromAddress": taker,
        "toAddress": taker,
        "slippage": str(slippage),
        "integrator": "halo-research-readonly",
    }
    if deny_okx:
        params["denyExchanges"] = "okx"
    t0 = time.time()
    resp = requests.get("https://li.quest/v1/quote", params=params, timeout=timeout_s)
    elapsed_ms = (time.time() - t0) * 1000
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text[:1000]}
    if resp.status_code != 200:
        return {
            "ok": False,
            "status_code": resp.status_code,
            "elapsed_ms": round(elapsed_ms, 1),
            "error": data,
        }
    text = json.dumps(data).lower()
    return {
        "ok": True,
        "status_code": resp.status_code,
        "elapsed_ms": round(elapsed_ms, 1),
        "tool": data.get("tool"),
        "tool_name": (data.get("toolDetails") or {}).get("name"),
        "to_amount_raw": int((data.get("estimate") or {}).get("toAmount") or 0),
        "to_amount_min_raw": int((data.get("estimate") or {}).get("toAmountMin") or 0),
        "approval_address": (data.get("estimate") or {}).get("approvalAddress"),
        "tx_to": (data.get("transactionRequest") or {}).get("to"),
        "gas_limit": intish((data.get("transactionRequest") or {}).get("gasLimit") or 0),
        "route_contains_denied": [part for part in DENIED_NAME_PARTS if part in text],
    }


def economics(cand: dict[str, Any], final_raw: int) -> dict[str, Any]:
    repay_raw = int(cand.get("working_capital_raw") or 0)
    gross = dec(final_raw - repay_raw, 6)
    gas = Decimal(str(cand.get("gas_cost_usdc") or 0))
    net_before_bribe = gross - gas
    bribe_share = Decimal(os.environ.get("MULTILEG_BRIBE_SHARE", "0.5"))
    bribe = max(Decimal(0), net_before_bribe) * bribe_share
    net = net_before_bribe - bribe
    margin = Decimal(str(cand.get("margin_usdc") or os.environ.get("MULTILEG_ANCHORED_MARGIN_USDC", "0.5")))
    return {
        "gross_usdc": fmt(gross, 8),
        "gas_usdc": fmt(gas, 8),
        "bribe_usdc": fmt(bribe, 8),
        "net_usdc": fmt(net, 8),
        "positive_after_margin": net > margin,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--out", default="diagnostics/lifi_shadow_probe_20260615.json")
    parser.add_argument("--slippage-bps", type=int, default=int(os.environ.get("MULTILEG_AGG_SLIPPAGE_BPS", "50")))
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()

    load_dotenv()
    taker = os.environ.get("MULTILEG_CONTRACT_ADDRESS", "")
    if not taker:
        raise SystemExit("MULTILEG_CONTRACT_ADDRESS missing")
    slippage = Decimal(args.slippage_bps) / Decimal(10000)

    results = []
    for path in latest_candidate_files(args.limit):
        cand = load_candidate(path)
        if not cand:
            continue
        leg = final_agg_leg(cand)
        if not leg:
            continue
        okx_floor_raw = int(leg.get("amount_out_raw") or 0)
        okx_econ = economics(cand, okx_floor_raw)
        row = {
            "file": str(path),
            "size_usdc": cand.get("size_usdc"),
            "label": path.stem.rsplit("_", 1)[-1],
            "native_weth_raw": int(leg.get("amount_in_raw") or 0),
            "native_weth": fmt(dec(int(leg.get("amount_in_raw") or 0), 18), 12),
            "okx_floor_raw": okx_floor_raw,
            "okx_tool": "okx",
            "okx_economics": okx_econ,
            "okx_reject_reason": cand.get("reject_reason"),
        }
        for mode, deny_okx in (("lifi_default", False), ("lifi_no_okx", True)):
            quote = lifi_quote(
                amount_raw=row["native_weth_raw"],
                taker=taker,
                slippage=slippage,
                deny_okx=deny_okx,
                timeout_s=args.timeout,
            )
            row[mode] = quote
            if quote.get("ok"):
                econ = economics(cand, int(quote["to_amount_min_raw"]))
                row[f"{mode}_economics"] = econ
                row[f"{mode}_exclusive_positive"] = (
                    not okx_econ["positive_after_margin"]
                    and econ["positive_after_margin"]
                    and not quote.get("route_contains_denied")
                )
            time.sleep(0.2)
        results.append(row)

    summary = {
        "generated_at": int(time.time()),
        "scope": "current_state_forward_shadow_from_saved_recent_candidates",
        "candidate_count": len(results),
        "slippage_bps": args.slippage_bps,
        "lifi_default_positive_exclusive": sum(1 for r in results if r.get("lifi_default_exclusive_positive")),
        "lifi_no_okx_positive_exclusive": sum(1 for r in results if r.get("lifi_no_okx_exclusive_positive")),
        "lifi_default_tools": {},
        "lifi_no_okx_tools": {},
        "results": results,
    }
    for mode in ("lifi_default", "lifi_no_okx"):
        counts: dict[str, int] = {}
        for r in results:
            key = str((r.get(mode) or {}).get("tool") or (r.get(mode) or {}).get("error") or "none")
            counts[key] = counts.get(key, 0) + 1
        summary[f"{mode}_tools"] = counts

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(out)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2, sort_keys=True))
    for r in results[:8]:
        print(
            r["label"],
            "weth", r["native_weth"],
            "okx_net", r["okx_economics"]["net_usdc"],
            "lifi_default", (r.get("lifi_default") or {}).get("tool"), (r.get("lifi_default_economics") or {}).get("net_usdc"),
            "lifi_no_okx", (r.get("lifi_no_okx") or {}).get("tool"), (r.get("lifi_no_okx_economics") or {}).get("net_usdc"),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
