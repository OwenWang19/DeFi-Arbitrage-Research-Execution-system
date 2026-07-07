#!/usr/bin/env python3
"""One self-developed router scan with optional two-eth_call private submit.

Default behavior is shadow-only. It scans, fetches a Native firm quote for the
best point, applies gas/bribe/margin gating, and writes a summary. If a deployed
contract is configured it can also run:

    eth_call(screen params) -> estimate_gas -> rebuild strict minProfitDelta
    -> eth_call(strict params) -> optional one-block private submit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from dotenv import load_dotenv
from web3 import Web3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")
load_dotenv(ROOT / ".env.local", override=True)

from config.settings import (  # noqa: E402
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    USDC_ADDRESS,
    USDC_DECIMALS,
    WETH_ADDRESS,
)
from executor.flashbots_client import FlashbotsClient  # noqa: E402
from executor.multileg_self_developed_router_executor import (  # noqa: E402
    DEFAULT_EXECUTOR_WALLET,
    MultiLegSelfDevelopedRouterExecutor,
    default_profit_receiver,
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

logger = logging.getLogger("multileg_selfdev_submit_once")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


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


def _parse_float_csv(raw: str | None, default: Sequence[float]) -> list[float]:
    if not raw:
        return list(default)
    out = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            out.append(float(part))
    return out or list(default)


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def _write_summary(path: str | Path, payload: dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_json_safe(payload), indent=2, sort_keys=True) + "\n")


def _default_taker() -> str:
    return (
        os.environ.get("MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS", "").strip()
        or os.environ.get("MULTILEG_HOT_TAKER", "").strip()
        or os.environ.get("MULTILEG_CONTRACT_ADDRESS", "").strip()
        or DEFAULT_EXECUTOR_WALLET
    )


def _new_summary(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "router": "self-developed",
        "status": "started",
        "label": args.label,
        "live_submit_requested": bool(args.live_submit),
        "contract": args.contract,
        "taker": args.taker,
    }


def _best_summary(result: SelfDevelopedScanResult) -> dict[str, Any]:
    best = result.best_point
    if best is None:
        return {}
    q = best.router_quote
    return {
        "phase": best.phase,
        "target_weth": best.target_weth,
        "native_usdc_in": best.native_usdc_in,
        "router_usdc_out": q.usdc_out if q else 0.0,
        "profit_usdc_no_gas": best.profit_usdc_no_gas,
        "legs": [leg.to_dict(q.weth_in_raw) for leg in q.legs] if q else [],
    }


async def _scan_once(
    args: argparse.Namespace,
) -> tuple[SelfDevelopedScanResult, NativeRFQClient, SelfDevelopedWethUsdcRouter]:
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
    result = scan_native_first_self_developed(
        native,
        router,
        grid=_parse_float_csv(args.grid, SELF_DEVELOPED_WETH_GRID),
        refine_max_points=args.refine_max_points,
    )
    result.metadata.update(
        {
            "taker": args.taker,
            "contract": args.contract,
            "psm": {
                "address": psm.address,
                "tout_wad": psm.tout_wad,
                "usdc_cap": psm.usdc_cap,
                "block_number": psm.block_number,
            },
        }
    )
    return result, native, router


async def run(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args.taker = args.taker or _default_taker()
    summary = _new_summary(args)
    started = time.perf_counter()

    native: NativeRFQClient | None = None
    try:
        result, native, router = await _scan_once(args)
        summary["best_scan"] = _best_summary(result)
        best = result.best_point
        if best is None or not best.ok or best.native_usdc_in_raw <= 0:
            summary["status"] = "no_scan_positive"
            return 0

        fq = await native.get_firm_quote(USDC_ADDRESS, WETH_ADDRESS, best.native_usdc_in_raw, args.taker)
        fq_point = firm_quote_point_from_native(
            fq,
            router,
            requested_target_weth=best.target_weth,
        )
        if fq_point is None:
            summary["status"] = "firm_quote_router_no_fill"
            summary["firm_quote"] = {
                "amount_in_raw": fq.amount_in_raw,
                "amount_out_raw": fq.amount_out_raw,
                "router": fq.router,
                "expiry": fq.expiry,
            }
            return 0

        result.firm_quote_point = fq_point
        summary["firm_quote"] = fq_point.to_dict()

        screen_w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        plan = MultiLegSelfDevelopedRouterExecutor.build_plan(
            w3=screen_w3,
            firm_quote=fq,
            firm_quote_point=fq_point,
            profit_receiver=args.profit_receiver or default_profit_receiver(),
            eth_price_usdc=args.eth_price,
            gas_units_for_min_profit=args.screen_gas_units,
            bribe_share=args.bribe_share,
            min_live_profit_usdc=args.min_live_profit_usdc,
            output_slippage_bps=args.output_slippage_bps,
            psm_fee_buffer_bps=args.psm_fee_buffer_bps,
        )
        summary["screen_plan"] = plan.to_summary()
        if plan.gross_profit_usdc < plan.min_profit_delta_usdc:
            summary["status"] = "not_profitable_after_screen_gas_bribe_margin"
            return 0

        if not args.contract:
            summary["status"] = "positive_no_contract_no_eth_call"
            return 0

        fb = FlashbotsClient(private_key=os.environ.get(args.private_key_env, None))
        executor = MultiLegSelfDevelopedRouterExecutor(flashbots_client=fb, contract_addr=args.contract)
        from_addr = args.from_addr or fb.account.address

        summary["eth_call_1"] = executor.eth_call(plan, from_addr=from_addr)
        if not summary["eth_call_1"].get("ok"):
            summary["status"] = "eth_call_1_failed"
            summary["calldata_diagnostics"] = executor.calldata_diagnostics(plan, from_addr=from_addr)
            return 0
        try:
            gas_estimate = executor.estimate_gas(plan, from_addr=from_addr)
        except Exception as exc:
            summary["status"] = "estimate_gas_failed"
            summary["estimate_gas_error"] = str(exc)
            return 0
        summary["estimate_gas"] = gas_estimate
        strict_plan = executor.rebuild_with_estimated_gas(plan, gas_estimate, multiplier=args.gas_multiplier)
        summary["strict_plan"] = strict_plan.to_summary()
        if strict_plan.gross_profit_usdc < strict_plan.min_profit_delta_usdc:
            summary["status"] = "not_profitable_after_estimate_gas"
            return 0
        summary["eth_call_2"] = executor.eth_call(strict_plan, from_addr=from_addr)
        if not summary["eth_call_2"].get("ok"):
            summary["status"] = "eth_call_2_failed"
            summary["calldata_diagnostics"] = executor.calldata_diagnostics(strict_plan, from_addr=from_addr)
            return 0

        if not args.live_submit:
            summary["status"] = "eth_call_passed_shadow_only"
            return 0
        if os.environ.get("SELF_DEVELOPED_ROUTER_I_UNDERSTAND_LIVE", "0") != "1":
            summary["status"] = "refused"
            summary["reason"] = "missing_SELF_DEVELOPED_ROUTER_I_UNDERSTAND_LIVE"
            return 2
        if os.environ.get("SELF_DEVELOPED_ROUTER_ENABLE_PRIVATE_SUBMIT", "0") != "1":
            summary["status"] = "refused"
            summary["reason"] = "missing_SELF_DEVELOPED_ROUTER_ENABLE_PRIVATE_SUBMIT"
            return 2

        gas_limit = args.gas_limit or int(math.ceil(gas_estimate * max(1.0, args.gas_multiplier)))
        tx = executor.build_tx(strict_plan, gas_limit=gas_limit)
        signed = fb.sign_transaction(tx)
        target_block = args.target_block or fb.w3.eth.block_number + 1
        submit_detail = await fb.send_bundle_once_detailed_and_wait([signed], target_block)
        summary["status"] = "submitted"
        summary["target_block"] = target_block
        summary["tx_hash"] = submit_detail.get("tx_hash", Web3.keccak(signed).hex())
        summary["submit_detail"] = submit_detail
        return 0
    except Exception as exc:
        summary["status"] = "error"
        summary["error"] = f"{type(exc).__name__}: {exc}"
        logger.exception("self-developed router submit once failed")
        return 1
    finally:
        summary["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
        if args.summary:
            _write_summary(args.summary, summary)
            logger.info("wrote summary %s status=%s", args.summary, summary.get("status"))
        if native is not None:
            await native.close()


def main() -> int:
    p = argparse.ArgumentParser(description="Self-developed router one-shot scan/gate/submit")
    p.add_argument("--label", default="self_developed_router_submit_once")
    p.add_argument("--grid", default=os.environ.get("SELF_DEVELOPED_ROUTER_WETH_GRID", ""))
    p.add_argument("--refine-max-points", type=int, default=SELF_DEVELOPED_REFINE_MAX_POINTS)
    p.add_argument("--chunk-size-weth", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_CHUNK_WETH",
        SELF_DEVELOPED_DEFAULT_CHUNK_WETH,
    ))
    p.add_argument("--contract", default=os.environ.get("MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS", ""))
    p.add_argument("--taker", default="")
    p.add_argument("--from", dest="from_addr", default=os.environ.get(
        "MULTILEG_SELF_DEVELOPED_ROUTER_EXECUTOR_EOA",
        DEFAULT_EXECUTOR_WALLET,
    ))
    p.add_argument("--profit-receiver", default=os.environ.get(
        "MULTILEG_SELF_DEVELOPED_ROUTER_PROFIT_RECEIVER",
        default_profit_receiver(),
    ))
    p.add_argument("--private-key-env", default=os.environ.get(
        "SELF_DEVELOPED_ROUTER_PRIVATE_KEY_ENV",
        "PRIVATE_KEY",
    ))
    p.add_argument("--eth-price", type=float, default=_env_float("MULTILEG_ETH_PRICE", 1900.0))
    p.add_argument("--screen-gas-units", type=int, default=_env_int(
        "SELF_DEVELOPED_ROUTER_SCREEN_GAS_UNITS",
        900_000,
    ))
    p.add_argument("--gas-multiplier", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_GAS_MULTIPLIER",
        1.15,
    ))
    p.add_argument("--gas-limit", type=int, default=_env_int("SELF_DEVELOPED_ROUTER_TX_GAS_LIMIT", 0))
    p.add_argument("--bribe-share", type=float, default=_env_float("SELF_DEVELOPED_ROUTER_BRIBE_SHARE", 0.70))
    p.add_argument("--min-live-profit-usdc", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_MIN_LIVE_PROFIT_USDC",
        _env_float("MULTILEG_ANCHORED_MARGIN_USDC", 0.5),
    ))
    p.add_argument("--output-slippage-bps", type=int, default=_env_int(
        "SELF_DEVELOPED_ROUTER_OUTPUT_SLIPPAGE_BPS",
        0,
    ))
    p.add_argument("--psm-fee-buffer-bps", type=int, default=_env_int(
        "SELF_DEVELOPED_ROUTER_PSM_FEE_BUFFER_BPS",
        1,
    ))
    p.add_argument("--target-block", type=int, default=0)
    p.add_argument("--live-submit", action=argparse.BooleanOptionalAction, default=_env_bool(
        "SELF_DEVELOPED_ROUTER_LIVE_SUBMIT",
        False,
    ))
    stamp = time.strftime("%Y%m%d_%H%M%S")
    p.add_argument("--summary", default=f"diagnostics/multileg_selfdev_submit_once_{stamp}.json")
    p.add_argument("--log-level", default=os.environ.get("SELF_DEVELOPED_ROUTER_LOG_LEVEL", "INFO"))
    args = p.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
