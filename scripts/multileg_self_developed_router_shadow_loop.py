#!/usr/bin/env python3
"""Block-timed shadow loop for the self-developed router line.

Defaults are intentionally conservative:
  - no live submit;
  - start each target-block scan about 7s before the target;
  - light-refresh pool state each round;
  - full-refresh tick structure every 120s;
  - fetch Native firm quote only when the no-gas scan is positive.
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
    SelfDevelopedWethUsdcRouter,
    firm_quote_point_from_native,
    load_lite_psm_state,
    scan_native_first_self_developed,
)

logger = logging.getLogger("multileg_selfdev_shadow_loop")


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
    out = [float(x.strip()) for x in raw.split(",") if x.strip()]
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


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_json_safe(payload), indent=2, sort_keys=True) + "\n")


def _default_taker() -> str:
    return (
        os.environ.get("MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS", "").strip()
        or os.environ.get("MULTILEG_HOT_TAKER", "").strip()
        or os.environ.get("MULTILEG_CONTRACT_ADDRESS", "").strip()
        or DEFAULT_EXECUTOR_WALLET
    )


class SelfDevLoopState:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.native = NativeRFQClient(
            quote_address=USDC_ADDRESS,
            quote_symbol="USDC",
            quote_decimals=USDC_DECIMALS,
        )
        self.usdc_uni = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=SELF_DEVELOPED_USDC_WETH_POOLS,
            quote_address=USDC_ADDRESS,
            quote_symbol="USDC",
            quote_decimals=USDC_DECIMALS,
        )
        self.dai_uni = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=SELF_DEVELOPED_DAI_WETH_POOLS,
            quote_address=DAI_ADDRESS,
            quote_symbol="DAI",
            quote_decimals=18,
        )
        self.psm = None
        self.last_full_refresh = 0.0
        self.fb: FlashbotsClient | None = None
        self.executor: MultiLegSelfDevelopedRouterExecutor | None = None

    async def initialize(self) -> None:
        await asyncio.gather(
            self.native.update_orderbook(),
            self.usdc_uni.initialize(),
            self.dai_uni.initialize(),
        )
        self.psm = await asyncio.get_event_loop().run_in_executor(None, load_lite_psm_state)
        self.last_full_refresh = time.time()
        if self.args.contract:
            self.fb = FlashbotsClient(private_key=os.environ.get(self.args.private_key_env, None))
            self.executor = MultiLegSelfDevelopedRouterExecutor(
                flashbots_client=self.fb,
                contract_addr=self.args.contract,
            )

    async def refresh_for_round(self) -> str:
        now = time.time()
        await self.native.update_orderbook()
        if now - self.last_full_refresh >= self.args.full_refresh_seconds:
            await asyncio.gather(
                self.usdc_uni.refresh_full_state(reason="selfdev-loop"),
                self.dai_uni.refresh_full_state(reason="selfdev-loop"),
            )
            refresh_mode = "full"
            self.last_full_refresh = time.time()
        else:
            await asyncio.gather(
                self.usdc_uni.refresh_light_state(),
                self.dai_uni.refresh_light_state(),
            )
            refresh_mode = "light"
        self.psm = await asyncio.get_event_loop().run_in_executor(None, load_lite_psm_state)
        return refresh_mode

    def router(self) -> SelfDevelopedWethUsdcRouter:
        return SelfDevelopedWethUsdcRouter(
            list(self.usdc_uni._pools.values()),
            list(self.dai_uni._pools.values()),
            self.psm,
            chunk_size_weth=self.args.chunk_size_weth,
        )

    async def close(self) -> None:
        await self.native.close()


async def _maybe_gate_and_submit(
    state: SelfDevLoopState,
    summary: dict[str, Any],
    fq,
    fq_point,
    target_block: int,
) -> None:
    args = state.args
    plan = MultiLegSelfDevelopedRouterExecutor.build_plan(
        w3=state.w3,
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
        return
    if state.executor is None:
        summary["status"] = "positive_no_contract_no_eth_call"
        return

    from_addr = args.from_addr or state.fb.account.address
    summary["eth_call_1"] = state.executor.eth_call(plan, from_addr=from_addr)
    if not summary["eth_call_1"].get("ok"):
        summary["status"] = "eth_call_1_failed"
        summary["calldata_diagnostics"] = state.executor.calldata_diagnostics(plan, from_addr=from_addr)
        return
    try:
        gas_estimate = state.executor.estimate_gas(plan, from_addr=from_addr)
    except Exception as exc:
        summary["status"] = "estimate_gas_failed"
        summary["estimate_gas_error"] = str(exc)
        return
    summary["estimate_gas"] = gas_estimate
    strict_plan = state.executor.rebuild_with_estimated_gas(
        plan,
        gas_estimate,
        multiplier=args.gas_multiplier,
    )
    summary["strict_plan"] = strict_plan.to_summary()
    if strict_plan.gross_profit_usdc < strict_plan.min_profit_delta_usdc:
        summary["status"] = "not_profitable_after_estimate_gas"
        return
    summary["eth_call_2"] = state.executor.eth_call(strict_plan, from_addr=from_addr)
    if not summary["eth_call_2"].get("ok"):
        summary["status"] = "eth_call_2_failed"
        summary["calldata_diagnostics"] = state.executor.calldata_diagnostics(strict_plan, from_addr=from_addr)
        return
    if not args.live_submit:
        summary["status"] = "eth_call_passed_shadow_only"
        return
    if os.environ.get("SELF_DEVELOPED_ROUTER_I_UNDERSTAND_LIVE", "0") != "1":
        summary["status"] = "refused_missing_live_ack"
        return
    if os.environ.get("SELF_DEVELOPED_ROUTER_ENABLE_PRIVATE_SUBMIT", "0") != "1":
        summary["status"] = "refused_missing_private_submit_flag"
        return
    if state.w3.eth.block_number >= target_block:
        summary["status"] = "too_late_for_target"
        return

    gas_limit = args.gas_limit or int(math.ceil(gas_estimate * max(1.0, args.gas_multiplier)))
    tx = state.executor.build_tx(strict_plan, gas_limit=gas_limit)
    signed = state.fb.sign_transaction(tx)
    submit_detail = await state.fb.send_bundle_once_detailed_and_wait([signed], target_block)
    summary["status"] = "submitted"
    summary["tx_hash"] = submit_detail.get("tx_hash", Web3.keccak(signed).hex())
    summary["submit_detail"] = submit_detail


async def _run_round(state: SelfDevLoopState, observed_block: int, target_block: int) -> dict[str, Any]:
    args = state.args
    started = time.perf_counter()
    summary: dict[str, Any] = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "router": "self-developed",
        "status": "started",
        "observed_block": observed_block,
        "target_block": target_block,
        "contract": args.contract,
        "taker": args.taker,
        "live_submit": bool(args.live_submit),
    }
    refresh_mode = await state.refresh_for_round()
    router = state.router()
    result = scan_native_first_self_developed(
        state.native,
        router,
        grid=_parse_float_csv(args.grid, SELF_DEVELOPED_WETH_GRID),
        refine_max_points=args.refine_max_points,
    )
    best = result.best_point
    summary["refresh_mode"] = refresh_mode
    if best is None or best.router_quote is None:
        summary["status"] = "no_scan_candidate"
    else:
        summary["best_scan"] = {
            "phase": best.phase,
            "target_weth": best.target_weth,
            "native_usdc_in": best.native_usdc_in,
            "router_usdc_out": best.router_quote.usdc_out,
            "profit_usdc_no_gas": best.profit_usdc_no_gas,
            "legs": [leg.to_dict(best.router_quote.weth_in_raw) for leg in best.router_quote.legs],
        }
        if best.profit_usdc_no_gas < args.firm_quote_min_profit_usdc:
            summary["status"] = "no_firm_quote_below_threshold"
        else:
            fq = await state.native.get_firm_quote(
                USDC_ADDRESS,
                WETH_ADDRESS,
                best.native_usdc_in_raw,
                args.taker,
            )
            fq_point = firm_quote_point_from_native(fq, router, requested_target_weth=best.target_weth)
            if fq_point is None:
                summary["status"] = "firm_quote_router_no_fill"
                summary["firm_quote"] = {
                    "amount_in_raw": fq.amount_in_raw,
                    "amount_out_raw": fq.amount_out_raw,
                    "router": fq.router,
                    "expiry": fq.expiry,
                }
            else:
                summary["firm_quote"] = fq_point.to_dict()
                await _maybe_gate_and_submit(state, summary, fq, fq_point, target_block)

    summary["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    return summary


async def run(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args.taker = args.taker or _default_taker()
    state = SelfDevLoopState(args)
    logger.info(
        "self-developed router loop starting contract=%s taker=%s live_submit=%s pre_target=%.2fs",
        args.contract or "",
        args.taker,
        args.live_submit,
        args.pre_target_seconds,
    )
    await state.initialize()
    output_dir = Path(args.output_dir)
    last_seen = state.w3.eth.block_number
    try:
        while True:
            while True:
                current = state.w3.eth.block_number
                if current > last_seen:
                    break
                await asyncio.sleep(args.poll_seconds)
            observed = current
            target = observed + 1
            last_seen = current

            start_at = time.time() + max(0.0, args.block_seconds - args.pre_target_seconds)
            delay = start_at - time.time()
            if delay > 0:
                await asyncio.sleep(delay)

            summary = await _run_round(state, observed, target)
            best = summary.get("best_scan", {}) or {}
            logger.info(
                "round target=%s status=%s refresh=%s elapsed=%sms bestProfit=%.6f",
                target,
                summary.get("status"),
                summary.get("refresh_mode", ""),
                summary.get("elapsed_ms"),
                float(best.get("profit_usdc_no_gas") or 0.0),
            )

            should_write = (
                args.write_all
                or "positive" in str(summary.get("status", ""))
                or "eth_call" in str(summary.get("status", ""))
                or "submitted" in str(summary.get("status", ""))
                or "error" in str(summary.get("status", ""))
                or summary.get("firm_quote") is not None
            )
            if should_write:
                stamp = time.strftime("%Y%m%d_%H%M%S")
                path = output_dir / f"multileg_selfdev_shadow_loop_{stamp}_target{target}.json"
                _write_json(path, summary)
                logger.info("wrote %s", path)
    finally:
        await state.close()


def main() -> int:
    p = argparse.ArgumentParser(description="Self-developed router block-timed shadow loop")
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
    p.add_argument("--block-seconds", type=float, default=_env_float("SELF_DEVELOPED_ROUTER_BLOCK_SECONDS", 12.0))
    p.add_argument("--pre-target-seconds", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_PRE_TARGET_SECONDS",
        7.0,
    ))
    p.add_argument("--poll-seconds", type=float, default=_env_float("SELF_DEVELOPED_ROUTER_POLL_SECONDS", 0.2))
    p.add_argument("--full-refresh-seconds", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_FULL_REFRESH_SECONDS",
        120.0,
    ))
    p.add_argument("--firm-quote-min-profit-usdc", type=float, default=_env_float(
        "SELF_DEVELOPED_ROUTER_FIRM_QUOTE_MIN_PROFIT_USDC",
        0.0,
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
    p.add_argument("--live-submit", action=argparse.BooleanOptionalAction, default=_env_bool(
        "SELF_DEVELOPED_ROUTER_LIVE_SUBMIT",
        False,
    ))
    p.add_argument("--output-dir", default="diagnostics")
    p.add_argument("--write-all", action=argparse.BooleanOptionalAction, default=_env_bool(
        "SELF_DEVELOPED_ROUTER_WRITE_ALL",
        False,
    ))
    p.add_argument("--log-level", default=os.environ.get("SELF_DEVELOPED_ROUTER_LOG_LEVEL", "INFO"))
    args = p.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
