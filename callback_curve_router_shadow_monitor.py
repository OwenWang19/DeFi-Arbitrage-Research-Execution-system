"""
callback_curve_router_shadow_monitor.py - Shadow monitor for Curve cross-quote routing.

This is a research-only process:
  - no Native firm quote
  - no calldata
  - no eth_call
  - no bundle simulation
  - no submit

It compares the existing same-quote router route with a Curve cross-quote route:
  final USDT: Native USDT->WETH, sell WETH into USDT pools plus USDC pools,
              convert USDC->USDT through Curve 3pool.
  final USDC: symmetric USDC route.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import logging.handlers
import os
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from web3 import Web3

from config.settings import (
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIORITY_FEE_GWEI,
)
from feeds.curve_3pool import Curve3PoolQuoter
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_curve_router_detector import CallbackCurveRouterDetector, CurveRouteOpportunity
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import CallbackRouterDetector, RouterOpportunity

logger = logging.getLogger(__name__)

CSV_FIELDS = [
    "timestamp",
    "block",
    "final_quote",
    "opposite_quote",
    "current_router_size_weth",
    "current_router_net_quote",
    "current_router_route",
    "curve_router_size_weth",
    "curve_router_net_quote",
    "curve_minus_current_quote",
    "curve_opposite_fraction",
    "curve_native_cost_quote",
    "curve_same_quote_revenue",
    "curve_opposite_quote_revenue",
    "curve_converted_revenue",
    "curve_total_revenue_quote",
    "curve_gas_cost_quote",
    "curve_spread_bps",
    "curve_route",
    "curve_profitable",
    "curve_beats_current",
    "cycle_ms",
]


@dataclass
class CurvePairContext:
    final_quote_symbol: str
    final_pair_name: str
    opposite_quote_symbol: str
    native: NativeRFQClient
    same_uni: UniswapV3Monitor
    opposite_uni: UniswapV3Monitor
    current_detector: CallbackRouterDetector
    curve_detector: CallbackCurveRouterDetector


def _setup_logging(level: str, label: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_curve_router_shadow_{label}_{stamp}.log"
    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level.upper())
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    fh = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=20 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    latest = "logs/callback_curve_router_shadow_latest.log"
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass
    return log_path


def _parse_split_fractions(raw: str) -> list[float]:
    values = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        values.append(float(part))
    return values


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor, priority_fee_gwei: float) -> tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(priority_fee_gwei, "gwei")
    max_fee = 2 * base_fee + priority
    max_fee_gwei = max_fee / 1e9
    if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )
    cost_gas_gwei = (base_fee * 1.05 + priority) / 1e9
    eth_quote = uni.get_spot_price()
    if eth_quote <= 0:
        raise ValueError("Uniswap spot price not available")
    return cost_gas_gwei, eth_quote


def _router_summary(opp: Optional[RouterOpportunity]) -> str:
    return opp.route_summary if opp else ""


def _curve_summary(opp: Optional[CurveRouteOpportunity]) -> str:
    return opp.route_summary if opp else ""


class CallbackCurveRouterShadowMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.curve = Curve3PoolQuoter(ETH_RPC_HTTP)
        self.stop = asyncio.Event()
        self.pair_cfgs = {cfg["quote_symbol"]: cfg for cfg in CALLBACK_PAIR_CONFIGS}
        self.pairs = self._build_pairs()
        self._last_full_refresh = 0.0
        self._csv_file = None
        self._csv_writer = None
        self.stats = {
            "cycles": 0,
            "curve_beats": 0,
            "curve_positive": 0,
            "current_positive": 0,
            "full_refresh": 0,
            "full_refresh_err": 0,
        }

    def _build_pairs(self) -> list[CurvePairContext]:
        usdt = self.pair_cfgs["USDT"]
        usdc = self.pair_cfgs["USDC"]

        native_usdt = NativeRFQClient(
            quote_address=usdt["quote_address"],
            quote_symbol=usdt["quote_symbol"],
            quote_decimals=usdt["quote_decimals"],
        )
        native_usdc = NativeRFQClient(
            quote_address=usdc["quote_address"],
            quote_symbol=usdc["quote_symbol"],
            quote_decimals=usdc["quote_decimals"],
        )
        uni_usdt = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=usdt["pools"],
            quote_address=usdt["quote_address"],
            quote_symbol=usdt["quote_symbol"],
            quote_decimals=usdt["quote_decimals"],
        )
        uni_usdc = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=usdc["pools"],
            quote_address=usdc["quote_address"],
            quote_symbol=usdc["quote_symbol"],
            quote_decimals=usdc["quote_decimals"],
        )
        split_fractions = _parse_split_fractions(self.args.split_fractions)

        return [
            CurvePairContext(
                final_quote_symbol="USDT",
                final_pair_name="WETH/USDT",
                opposite_quote_symbol="USDC",
                native=native_usdt,
                same_uni=uni_usdt,
                opposite_uni=uni_usdc,
                current_detector=CallbackRouterDetector(native_usdt, uni_usdt),
                curve_detector=CallbackCurveRouterDetector(
                    native_usdt,
                    native_usdc,
                    uni_usdt,
                    uni_usdc,
                    self.curve,
                    "USDT",
                    "USDC",
                    split_fractions=split_fractions,
                    use_sampled_curve_rate=self.args.curve_pricing_mode == "sampled",
                    sample_curve_amount=self.args.curve_sample_amount,
                    chunk_size_weth=self.args.curve_chunk_size_weth,
                    curve_table_points=self.args.curve_table_points,
                ),
            ),
            CurvePairContext(
                final_quote_symbol="USDC",
                final_pair_name="WETH/USDC",
                opposite_quote_symbol="USDT",
                native=native_usdc,
                same_uni=uni_usdc,
                opposite_uni=uni_usdt,
                current_detector=CallbackRouterDetector(native_usdc, uni_usdc),
                curve_detector=CallbackCurveRouterDetector(
                    native_usdc,
                    native_usdt,
                    uni_usdc,
                    uni_usdt,
                    self.curve,
                    "USDC",
                    "USDT",
                    split_fractions=split_fractions,
                    use_sampled_curve_rate=self.args.curve_pricing_mode == "sampled",
                    sample_curve_amount=self.args.curve_sample_amount,
                    chunk_size_weth=self.args.curve_chunk_size_weth,
                    curve_table_points=self.args.curve_table_points,
                ),
            ),
        ]

    async def run(self) -> None:
        log_path = _setup_logging(self.args.log_level, self.args.log_label)
        self._open_csv()
        self._install_signal_handlers()
        logger.info("=" * 72)
        logger.info("CALLBACK CURVE ROUTER SHADOW - no firm quote, no submit")
        logger.info("  log              : %s", log_path)
        logger.info("  csv              : %s", self.args.csv_path)
        logger.info("  rpc              : %s", ETH_RPC_HTTP)
        logger.info("  mode             : %s", self.args.mode)
        logger.info("  preBlock         : %.1fs", self.args.pre_block_seconds)
        logger.info("  currentGasUnits  : %d", self.args.current_router_gas_units)
        logger.info("  curveGasUnits    : %d", self.args.curve_router_gas_units)
        logger.info("  curvePricingMode : %s", self.args.curve_pricing_mode)
        logger.info("  curveSampleAmount: %.2f", self.args.curve_sample_amount)
        logger.info("  curveChunkWETH   : %.6f", self.args.curve_chunk_size_weth)
        logger.info("  curveTablePoints : %d", self.args.curve_table_points)
        logger.info("  splitFractions   : %s (legacy, unused by generalized cutting)", self.args.split_fractions)
        logger.info("=" * 72)

        try:
            tokens = await asyncio.to_thread(self.curve.verify_3pool_tokens)
            logger.info("Curve 3pool tokens: %s", tokens)
        except Exception as exc:
            logger.warning("Curve 3pool token verification failed: %s", exc)

        await self._initialize()
        if self.args.mode == "once":
            await self._run_cycle(self.w3.eth.block_number)
            return
        if self.args.mode == "poll":
            await self._run_poll()
        else:
            await self._run_block_mode()

    async def _initialize(self) -> None:
        logger.info("Initializing Native orderbooks and Uniswap pool states...")
        natives = {id(pair.native): pair.native for pair in self.pairs}.values()
        unis = {id(pair.same_uni): pair.same_uni for pair in self.pairs}.values()
        await asyncio.gather(
            *(native.update_orderbook() for native in natives),
            *(uni.initialize() for uni in unis),
        )
        self._last_full_refresh = time.time()
        for pair in self.pairs:
            logger.info(
                "Pair %s same=%s opposite=%s",
                pair.final_pair_name,
                " | ".join(f"{p['name']}={p['price']:.2f}" for p in pair.same_uni.pool_summary()),
                " | ".join(f"{p['name']}={p['price']:.2f}" for p in pair.opposite_uni.pool_summary()),
            )

    async def _run_poll(self) -> None:
        while not self.stop.is_set():
            await self._run_cycle(self.w3.eth.block_number)
            if self.args.cycles and self.stats["cycles"] >= self.args.cycles:
                break
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.args.interval_seconds)
            except asyncio.TimeoutError:
                pass

    async def _run_block_mode(self) -> None:
        last_block = self.w3.eth.block_number
        logger.info("[BLOCK] starting from #%d", last_block)
        while not self.stop.is_set():
            block = self.w3.eth.block_number
            if block != last_block:
                last_block = block
                wait = max(0.0, self.args.block_seconds - self.args.pre_block_seconds)
                logger.info("[BLOCK] #%d seen; waiting %.1fs", block, wait)
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                    break
                except asyncio.TimeoutError:
                    await self._run_cycle(block)
                    if self.args.cycles and self.stats["cycles"] >= self.args.cycles:
                        break
            else:
                await asyncio.sleep(0.2)

    async def _run_cycle(self, block: int) -> None:
        started = time.time()
        self.stats["cycles"] += 1
        await self._maybe_full_refresh()

        natives = {id(pair.native): pair.native for pair in self.pairs}.values()
        unis = {id(pair.same_uni): pair.same_uni for pair in self.pairs}.values()
        await asyncio.gather(*(uni.refresh_light_state() for uni in unis))
        await asyncio.gather(*(native.update_orderbook() for native in natives))

        price_uni = self.pairs[0].same_uni
        gas_gwei, eth_quote = _gas_and_eth_price(self.w3, price_uni, self.args.priority_fee_gwei)
        current_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=self.args.current_router_gas_units,
        )
        curve_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=self.args.curve_router_gas_units,
        )

        for pair in self.pairs:
            current = pair.current_detector.find_best_candidate(current_gas_cost)
            curve = pair.curve_detector.find_best_candidate(curve_gas_cost)
            self._record(block, pair, current, curve, started)
            current_net = current.estimated_profit_quote if current else None
            curve_net = curve.estimated_profit_quote if curve else None
            delta = (
                curve_net - current_net
                if current_net is not None and curve_net is not None
                else None
            )
            if current_net is not None and current_net > self.args.min_profit_quote:
                self.stats["current_positive"] += 1
            if curve_net is not None and curve_net > self.args.min_profit_quote:
                self.stats["curve_positive"] += 1
            if delta is not None and delta > self.args.min_curve_delta_quote:
                self.stats["curve_beats"] += 1
            logger.info(
                "[CURVE SHADOW] final=%s current=%s curve=%s delta=%s route=%s",
                pair.final_quote_symbol,
                f"{current_net:.4f}" if current_net is not None else "<none>",
                f"{curve_net:.4f}" if curve_net is not None else "<none>",
                f"{delta:.4f}" if delta is not None else "<none>",
                _curve_summary(curve),
            )

        logger.info(
            "[STATS] cycles=%d currentPositive=%d curvePositive=%d curveBeats=%d fullRefresh=%d fullRefreshErr=%d",
            self.stats["cycles"],
            self.stats["current_positive"],
            self.stats["curve_positive"],
            self.stats["curve_beats"],
            self.stats["full_refresh"],
            self.stats["full_refresh_err"],
        )
        logger.info("[CYCLE] block=%d done in %.0fms", block, (time.time() - started) * 1000)

    async def _maybe_full_refresh(self) -> None:
        if time.time() - self._last_full_refresh < self.args.full_refresh_seconds:
            return
        started = time.time()
        unis = {id(pair.same_uni): pair.same_uni for pair in self.pairs}.values()
        try:
            await asyncio.gather(
                *(uni.refresh_full_state(reason="curve-router-shadow-periodic") for uni in unis)
            )
            self._last_full_refresh = time.time()
            self.stats["full_refresh"] += 1
            logger.info("[FULL_REFRESH] refreshed Uniswap tick states in %.0fms", (time.time() - started) * 1000)
        except Exception as exc:
            self.stats["full_refresh_err"] += 1
            logger.warning("[FULL_REFRESH ERROR] %s", exc)

    def _record(
        self,
        block: int,
        pair: CurvePairContext,
        current: Optional[RouterOpportunity],
        curve: Optional[CurveRouteOpportunity],
        started: float,
    ) -> None:
        current_net = current.estimated_profit_quote if current else None
        curve_net = curve.estimated_profit_quote if curve else None
        delta = (
            curve_net - current_net
            if current_net is not None and curve_net is not None
            else None
        )
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "block": block,
            "final_quote": pair.final_quote_symbol,
            "opposite_quote": pair.opposite_quote_symbol,
            "current_router_size_weth": current.size_weth if current else "",
            "current_router_net_quote": current_net if current_net is not None else "",
            "current_router_route": _router_summary(current),
            "curve_router_size_weth": curve.size_weth if curve else "",
            "curve_router_net_quote": curve_net if curve_net is not None else "",
            "curve_minus_current_quote": delta if delta is not None else "",
            "curve_opposite_fraction": curve.opposite_fraction if curve else "",
            "curve_native_cost_quote": curve.native_cost_quote if curve else "",
            "curve_same_quote_revenue": curve.same_quote_revenue if curve else "",
            "curve_opposite_quote_revenue": curve.opposite_quote_revenue if curve else "",
            "curve_converted_revenue": curve.curve_converted_revenue if curve else "",
            "curve_total_revenue_quote": curve.total_revenue_quote if curve else "",
            "curve_gas_cost_quote": curve.gas_cost_quote if curve else "",
            "curve_spread_bps": curve.spread_bps if curve else "",
            "curve_route": _curve_summary(curve),
            "curve_profitable": bool(curve_net is not None and curve_net > self.args.min_profit_quote),
            "curve_beats_current": bool(delta is not None and delta > self.args.min_curve_delta_quote),
            "cycle_ms": (time.time() - started) * 1000,
        }
        self._csv_writer.writerow(row)
        self._csv_file.flush()

    def _open_csv(self) -> None:
        os.makedirs("reports", exist_ok=True)
        if not self.args.csv_path:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.args.csv_path = f"reports/callback_curve_router_shadow_{self.args.log_label}_{stamp}.csv"
        self._csv_file = open(self.args.csv_path, "w", newline="", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=CSV_FIELDS)
        self._csv_writer.writeheader()

    def _install_signal_handlers(self) -> None:
        def _handler(*_):
            logger.info("Stop requested")
            self.stop.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                asyncio.get_running_loop().add_signal_handler(sig, _handler)
            except NotImplementedError:
                signal.signal(sig, lambda *_: _handler())

    async def close(self) -> None:
        natives = {id(pair.native): pair.native for pair in self.pairs}.values()
        await asyncio.gather(*(native.close() for native in natives), return_exceptions=True)
        if self._csv_file:
            self._csv_file.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Shadow monitor for Curve cross-quote router")
    parser.add_argument("--mode", choices=["once", "poll", "block"], default="once")
    parser.add_argument("--cycles", type=int, default=0, help="Stop after N cycles; 0 means unlimited")
    parser.add_argument("--interval-seconds", type=float, default=12.0)
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--pre-block-seconds", type=float, default=7.0)
    parser.add_argument("--priority-fee-gwei", type=float, default=float(PRIORITY_FEE_GWEI))
    parser.add_argument("--current-router-gas-units", type=int, default=450_000)
    parser.add_argument("--curve-router-gas-units", type=int, default=650_000)
    parser.add_argument("--curve-pricing-mode", choices=["sampled", "exact"], default="sampled")
    parser.add_argument("--curve-sample-amount", type=float, default=100_000.0)
    parser.add_argument("--curve-chunk-size-weth", type=float, default=0.01)
    parser.add_argument("--curve-table-points", type=int, default=96)
    parser.add_argument("--full-refresh-seconds", type=float, default=300.0)
    parser.add_argument("--min-profit-quote", type=float, default=0.5)
    parser.add_argument("--min-curve-delta-quote", type=float, default=0.0)
    parser.add_argument("--split-fractions", default="0,0.25,0.5,0.75,1")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--log-label", default="curve_shadow")
    parser.add_argument("--csv-path", default="")
    args = parser.parse_args()

    monitor = CallbackCurveRouterShadowMonitor(args)
    try:
        asyncio.run(monitor.run())
    finally:
        try:
            asyncio.run(monitor.close())
        except RuntimeError:
            pass


if __name__ == "__main__":
    main()
