#!/usr/bin/env python3
"""Run one self-developed router shadow scan with Native firm quote confirmation.

This is read-only/shadow. It does not submit, sign, restart, or touch live
processes. The firm quote is fetched only to confirm the best scanned point with
Native's executable exact-in amountIn/amountOut.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
import time
from pathlib import Path
from typing import Sequence

from dotenv import load_dotenv

load_dotenv(".env")
load_dotenv(".env.local", override=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import (  # noqa: E402
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    USDC_ADDRESS,
    USDC_DECIMALS,
    WETH_ADDRESS,
)
from feeds.native_rfq import NativeRFQClient  # noqa: E402
from feeds.uniswap_v3_pool import UniswapV3Monitor  # noqa: E402
from optimizer.multileg_self_developed_router import (  # noqa: E402
    DAI_ADDRESS,
    SELF_DEVELOPED_DAI_WETH_POOLS,
    SELF_DEVELOPED_DEFAULT_CHUNK_WETH,
    SELF_DEVELOPED_REFINE_MAX_POINTS,
    SELF_DEVELOPED_USDC_WETH_POOLS,
    SELF_DEVELOPED_WETH_GRID,
    SelfDevelopedScanResult,
    SelfDevelopedWethUsdcRouter,
    firm_quote_point_from_native,
    load_lite_psm_state,
    scan_native_first_self_developed,
)


def _parse_float_csv(raw: str | None, default: Sequence[float]) -> list[float]:
    if not raw:
        return list(default)
    out: list[float] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        out.append(float(part))
    return out or list(default)


def _default_taker() -> str:
    for key in (
        "MULTILEG_HOT_TAKER",
        "MULTILEG_CONTRACT_ADDRESS",
        "MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS",
        "MULTILEG_EXECUTOR_EOA",
    ):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return ""


def _point_rows(result: SelfDevelopedScanResult) -> list[dict]:
    rows = []
    for p in [*result.coarse_points, *result.refine_points]:
        q = p.router_quote
        rows.append(
            {
                "phase": p.phase,
                "target_weth": p.target_weth,
                "ok": p.ok,
                "reject_reason": p.reject_reason,
                "native_usdc_in": p.native_usdc_in,
                "native_vwap": p.native_vwap_usdc_per_weth,
                "router_usdc_out": q.usdc_out if q else 0.0,
                "router_vwap": q.vwap_usdc_per_weth if q else 0.0,
                "profit_usdc_no_gas": p.profit_usdc_no_gas,
                "active_legs": len(q.legs) if q else 0,
                "route_summary": _route_summary(q) if q else "",
            }
        )
    return rows


def _route_summary(quote) -> str:
    if not quote:
        return ""
    parts = []
    for leg in quote.legs:
        parts.append(f"{leg.venue}:{leg.weth_in:.4f}W->{leg.usdc_out:.2f}USDC")
    return " | ".join(parts)


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _print_best(result: SelfDevelopedScanResult) -> None:
    best = result.best_point
    if best is None:
        print("[SELFDEV SHADOW] no valid best point")
        return
    print(
        "[SELFDEV SHADOW] best_scan "
        f"phase={best.phase} target={best.target_weth:.6f}W "
        f"native_in={best.native_usdc_in:.6f}USDC "
        f"router_out={best.router_quote.usdc_out if best.router_quote else 0:.6f}USDC "
        f"profit_no_gas={best.profit_usdc_no_gas:.6f}USDC"
    )
    if best.router_quote:
        for leg in best.router_quote.legs:
            print(
                "  [SELFDEV LEG] "
                f"{leg.route} {leg.venue} weth={leg.weth_in:.6f} "
                f"usdc={leg.usdc_out:.6f} dai={leg.dai_out:.6f}"
            )


async def run(args: argparse.Namespace) -> int:
    taker = args.taker or _default_taker()
    if args.firm_quote and not taker:
        print("firm quote requested but no taker address found; pass --taker", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    print("[SELFDEV SHADOW] loading Native USDC orderbook and 6 UniV3 virtual pools")
    native = NativeRFQClient(
        quote_address=USDC_ADDRESS,
        quote_symbol="USDC",
        quote_decimals=USDC_DECIMALS,
    )
    usdc_uni = UniswapV3Monitor(
        ETH_RPC_HTTP,
        ETH_RPC_WS,
        pools=SELF_DEVELOPED_USDC_WETH_POOLS,
        quote_address=USDC_ADDRESS,
        quote_symbol="USDC",
        quote_decimals=USDC_DECIMALS,
    )
    dai_uni = UniswapV3Monitor(
        ETH_RPC_HTTP,
        ETH_RPC_WS,
        pools=SELF_DEVELOPED_DAI_WETH_POOLS,
        quote_address=DAI_ADDRESS,
        quote_symbol="DAI",
        quote_decimals=18,
    )

    try:
        await asyncio.gather(
            native.update_orderbook(),
            usdc_uni.initialize(),
            dai_uni.initialize(),
        )
        psm = await asyncio.get_event_loop().run_in_executor(None, load_lite_psm_state)
        router = SelfDevelopedWethUsdcRouter(
            list(usdc_uni._pools.values()),
            list(dai_uni._pools.values()),
            psm,
            chunk_size_weth=args.chunk_size_weth,
        )
        grid = _parse_float_csv(args.grid, SELF_DEVELOPED_WETH_GRID)
        result = scan_native_first_self_developed(
            native,
            router,
            grid=grid,
            refine_max_points=args.refine_max_points,
        )
        result.metadata.update(
            {
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                "firm_quote_enabled": bool(args.firm_quote),
                "taker": taker if args.firm_quote else "",
                "usdc_pools": SELF_DEVELOPED_USDC_WETH_POOLS,
                "dai_pools": SELF_DEVELOPED_DAI_WETH_POOLS,
                "psm": {
                    "address": psm.address,
                    "gem": psm.gem,
                    "pocket": psm.pocket,
                    "tout_wad": psm.tout_wad,
                    "rate_usdc_per_dai": psm.rate_usdc_per_dai,
                    "usdc_cap": psm.usdc_cap,
                    "block_number": psm.block_number,
                },
                "chunk_size_weth": args.chunk_size_weth,
                "elapsed_load_scan_ms": round((time.perf_counter() - t0) * 1000),
            }
        )
        _print_best(result)

        if args.firm_quote and result.best_point is not None:
            amount_raw = result.best_point.native_usdc_in_raw
            print(
                "[SELFDEV SHADOW] fetching Native firm quote for best "
                f"amountIn={amount_raw} raw USDC target={result.best_point.target_weth:.6f}W"
            )
            fq = await native.get_firm_quote(USDC_ADDRESS, WETH_ADDRESS, amount_raw, taker)
            fq_point = firm_quote_point_from_native(
                fq,
                router,
                requested_target_weth=result.best_point.target_weth,
            )
            result.firm_quote_point = fq_point
            if fq_point is None:
                print("[SELFDEV SHADOW] firm quote received but self-developed router could not fill actual WETH")
            else:
                print(
                    "[SELFDEV SHADOW] firm_quote_confirmed "
                    f"amountIn={fq_point.amount_in_usdc:.6f}USDC "
                    f"amountOut={fq_point.amount_out_weth:.9f}W "
                    f"routerOut={fq_point.router_quote.usdc_out:.6f}USDC "
                    f"profit_no_gas={fq_point.profit_usdc_no_gas:.6f}USDC "
                    f"router={fq_point.router} selector={fq_point.calldata_selector}"
                )
                for leg in fq_point.router_quote.legs:
                    print(
                        "  [SELFDEV FIRM LEG] "
                        f"{leg.route} {leg.venue} weth={leg.weth_in:.6f} "
                        f"usdc={leg.usdc_out:.6f} dai={leg.dai_out:.6f}"
                    )
                if args.save_firm_calldata:
                    result.metadata["firm_quote_calldata"] = fq.calldata
                    result.metadata["firm_quote_raw"] = fq.raw

        out_dir = Path(args.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        label = args.label or "self_developed_router_shadow"
        json_path = out_dir / f"multileg_{label}_{stamp}.json"
        csv_path = out_dir / f"multileg_{label}_{stamp}.csv"
        json_path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        _write_csv(csv_path, _point_rows(result))
        print(f"[SELFDEV SHADOW] wrote {json_path}")
        print(f"[SELFDEV SHADOW] wrote {csv_path}")
        return 0
    finally:
        await native.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Self-developed Native-first WETH->USDC router shadow scan")
    parser.add_argument("--grid", default=os.environ.get("SELF_DEVELOPED_ROUTER_WETH_GRID", ""))
    parser.add_argument("--refine-max-points", type=int, default=SELF_DEVELOPED_REFINE_MAX_POINTS)
    parser.add_argument("--chunk-size-weth", type=float, default=float(os.environ.get(
        "SELF_DEVELOPED_ROUTER_CHUNK_WETH",
        SELF_DEVELOPED_DEFAULT_CHUNK_WETH,
    )))
    parser.add_argument("--taker", default="")
    parser.add_argument("--firm-quote", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--save-firm-calldata", action="store_true")
    parser.add_argument("--output-dir", default="diagnostics")
    parser.add_argument("--label", default="self_developed_router_shadow_firmquote")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
