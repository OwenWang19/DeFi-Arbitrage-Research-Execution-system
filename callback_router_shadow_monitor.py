"""
callback_router_shadow_monitor.py - Shadow monitor for router/split callback.

This script does not fetch firm quotes and never submits transactions. It
continuously compares the router split-route candidate against the existing
single-pool baseline, pair by pair:

  WETH/USDT routes only split across USDT pools.
  WETH/USDC routes only split across USDC pools.

Run with the project environment:
  /Users/wangjiashu/quant_env/bin/python callback_router_shadow_monitor.py
"""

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
from typing import Optional, Tuple

from web3 import Web3

from config.settings import (
    CALLBACK_GAS_LIMIT,
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIORITY_FEE_GWEI,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import CallbackOpportunityDetector
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import CallbackRouterDetector, RouterOpportunity

logger = logging.getLogger(__name__)

CSV_FIELDS = [
    "timestamp",
    "block",
    "pair",
    "quote_symbol",
    "gas_price_gwei",
    "gas_cost_quote",
    "router_direction",
    "router_size_weth",
    "router_est_net_quote",
    "router_native_vwap",
    "router_amm_vwap",
    "router_spread_bps",
    "router_route",
    "router_profitable",
    "single_direction",
    "single_pool",
    "single_size_weth",
    "single_est_net_quote",
    "single_native_vwap",
    "single_uni_vwap",
    "single_spread_bps",
    "router_minus_single_quote",
    "cycle_ms",
]


@dataclass
class RouterPairContext:
    name: str
    quote_symbol: str
    native: NativeRFQClient
    uni: UniswapV3Monitor
    router_detector: CallbackRouterDetector
    single_detector: CallbackOpportunityDetector


def _setup_logging(level: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_router_shadow_{stamp}.log"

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
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)

    latest = "logs/callback_router_shadow_latest.log"
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass
    return log_path


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> Tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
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


def _route_summary(opp: Optional[RouterOpportunity]) -> str:
    if opp is None:
        return ""
    return ";".join(
        f"{leg.pool_name}:{leg.size_weth:.8f}:{leg.pct:.2f}"
        for leg in opp.legs
        if leg.size_weth > 0
    )


class CallbackRouterShadowMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.stop = asyncio.Event()
        self.pairs = self._build_pairs()
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None
        self._block_seen_times: dict[int, float] = {}
        self._csv_file = None
        self._csv_writer = None

    def _build_pairs(self) -> list[RouterPairContext]:
        pairs: list[RouterPairContext] = []
        for cfg in CALLBACK_PAIR_CONFIGS:
            if self.args.pair and cfg["name"].lower() != self.args.pair.lower():
                continue

            native = NativeRFQClient(
                quote_address=cfg["quote_address"],
                quote_symbol=cfg["quote_symbol"],
                quote_decimals=cfg["quote_decimals"],
            )
            uni = UniswapV3Monitor(
                ETH_RPC_HTTP,
                ETH_RPC_WS,
                pools=cfg["pools"],
                quote_address=cfg["quote_address"],
                quote_symbol=cfg["quote_symbol"],
                quote_decimals=cfg["quote_decimals"],
            )
            pairs.append(
                RouterPairContext(
                    name=cfg["name"],
                    quote_symbol=cfg["quote_symbol"],
                    native=native,
                    uni=uni,
                    router_detector=CallbackRouterDetector(native, uni),
                    single_detector=CallbackOpportunityDetector(native, uni),
                )
            )
        return pairs

    async def run(self) -> int:
        self._install_signal_handlers()
        os.makedirs("reports", exist_ok=True)
        csv_path = self.args.csv_path or (
            "reports/callback_router_shadow_"
            + datetime.now().strftime("%Y%m%d_%H%M%S")
            + ".csv"
        )
        self._csv_file = open(csv_path, "a", newline="", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=CSV_FIELDS)
        if self._csv_file.tell() == 0:
            self._csv_writer.writeheader()
            self._csv_file.flush()

        logger.info("=" * 72)
        logger.info("CALLBACK ROUTER SHADOW MONITOR - no firm quote, no submit")
        logger.info("  rpc              : %s", ETH_RPC_HTTP)
        logger.info("  preBlockSeconds  : %.2f", self.args.pre_block_seconds)
        logger.info("  blockSeconds     : %.2f", self.args.block_seconds)
        logger.info("  fullRefresh      : %.1fs", self.args.full_refresh_seconds)
        logger.info("  minProfit        : %.4f quote", self.args.min_profit_quote)
        logger.info("  csv              : %s", csv_path)
        logger.info("=" * 72)

        try:
            await self._initialize()
            await self._block_loop()
        finally:
            await self._close()
        return 0

    async def _initialize(self) -> None:
        logger.info("Fetching Native orderbooks and full initializing all router pools...")
        tasks = []
        for pair in self.pairs:
            tasks.append(pair.native.update_orderbook())
            tasks.append(pair.uni.initialize())
        await asyncio.gather(*tasks)
        self._last_full_refresh = time.time()
        self._log_pool_summaries()

    async def _block_loop(self) -> None:
        last_block = None
        while not self.stop.is_set():
            block = self.w3.eth.block_number
            if block != last_block:
                last_block = block
                self._block_seen_times[block] = time.time()
                wait = max(0.0, self.args.block_seconds - self.args.pre_block_seconds)
                logger.info(
                    "[BLOCK] #%d seen; waiting %.2fs to sample near next block -%.2fs",
                    block,
                    wait,
                    self.args.pre_block_seconds,
                )
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                    break
                except asyncio.TimeoutError:
                    await self._run_cycle(block)
            else:
                await asyncio.sleep(0.25)

    async def _run_cycle(self, observed_block: int) -> None:
        started = time.time()
        await self._maybe_full_refresh()
        await self._refresh_hot_state()
        await asyncio.gather(*(pair.native.update_orderbook() for pair in self.pairs))

        price_uni = next((pair.uni for pair in self.pairs if pair.uni.is_ready()), self.pairs[0].uni)
        gas_gwei, eth_quote = _gas_and_eth_price(self.w3, price_uni)
        gas_cost_quote = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=self.args.gas_limit,
        )

        positive_routes = []
        for pair in self.pairs:
            router_best = pair.router_detector.find_best_candidate(
                gas_cost_quote,
                directions=self.args.directions,
            )
            single_best = pair.single_detector.find_best_candidate(gas_cost_quote)
            router_profit = router_best.estimated_profit_quote if router_best else None
            single_profit = single_best.estimated_profit_quote if single_best else None
            delta = None
            if router_profit is not None and single_profit is not None:
                delta = router_profit - single_profit

            profitable = bool(router_profit is not None and router_profit > self.args.min_profit_quote)
            if profitable:
                positive_routes.append((pair, router_best))
                logger.info(
                    "[ROUTER PROFIT] pair=%s size=%.4fW net=%.4f %s route=%s",
                    pair.name,
                    router_best.size_weth,
                    router_best.estimated_profit_quote,
                    pair.quote_symbol,
                    router_best.route_summary,
                )
            else:
                logger.info(
                    "[ROUTER BEST] pair=%s size=%s net=%s %s route=%s",
                    pair.name,
                    f"{router_best.size_weth:.4f}W" if router_best else "<none>",
                    f"{router_best.estimated_profit_quote:.4f}" if router_best else "<none>",
                    pair.quote_symbol,
                    router_best.route_summary if router_best else "",
                )

            self._write_row(
                observed_block,
                pair,
                router_best,
                single_best,
                gas_gwei,
                gas_cost_quote,
                delta,
                started,
            )

        if len(positive_routes) > 1:
            logger.info(
                "[MULTI ROUTE] %d profitable same-cycle routes recorded independently",
                len(positive_routes),
            )

        logger.info("[CYCLE] block=%d done in %.0fms", observed_block, (time.time() - started) * 1000)

    async def _refresh_hot_state(self) -> None:
        t0 = time.time()
        await asyncio.gather(*(pair.uni.refresh_light_state() for pair in self.pairs))
        logger.info("[HOT_STATE] refreshed all router pools in %.0fms", (time.time() - t0) * 1000)

    async def _maybe_full_refresh(self) -> None:
        now = time.time()
        if now - self._last_full_refresh < self.args.full_refresh_seconds:
            return
        if self._full_refresh_task and not self._full_refresh_task.done():
            return
        self._last_full_refresh = now
        self._full_refresh_task = asyncio.create_task(self._full_refresh_background())

    async def _full_refresh_background(self) -> None:
        started = time.time()
        try:
            await asyncio.gather(
                *(pair.uni.refresh_full_state(reason="router-shadow-periodic") for pair in self.pairs)
            )
            logger.info("[FULL_REFRESH] completed in %.0fms", (time.time() - started) * 1000)
        except Exception as exc:
            logger.warning("[FULL_REFRESH ERROR] %s", exc)

    def _write_row(
        self,
        block: int,
        pair: RouterPairContext,
        router_best,
        single_best,
        gas_gwei: float,
        gas_cost_quote: float,
        delta: Optional[float],
        started: float,
    ) -> None:
        if self._csv_writer is None:
            return
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "block": block,
            "pair": pair.name,
            "quote_symbol": pair.quote_symbol,
            "gas_price_gwei": gas_gwei,
            "gas_cost_quote": gas_cost_quote,
            "router_direction": router_best.direction if router_best else "",
            "router_size_weth": router_best.size_weth if router_best else "",
            "router_est_net_quote": router_best.estimated_profit_quote if router_best else "",
            "router_native_vwap": router_best.native_vwap if router_best else "",
            "router_amm_vwap": router_best.amm_vwap if router_best else "",
            "router_spread_bps": router_best.spread_bps if router_best else "",
            "router_route": _route_summary(router_best),
            "router_profitable": bool(
                router_best and router_best.estimated_profit_quote > self.args.min_profit_quote
            ),
            "single_direction": single_best.direction if single_best else "",
            "single_pool": single_best.pool_name if single_best else "",
            "single_size_weth": single_best.size_weth if single_best else "",
            "single_est_net_quote": single_best.estimated_profit_quote if single_best else "",
            "single_native_vwap": single_best.native_vwap if single_best else "",
            "single_uni_vwap": single_best.uni_vwap if single_best else "",
            "single_spread_bps": single_best.spread_bps if single_best else "",
            "router_minus_single_quote": delta if delta is not None else "",
            "cycle_ms": (time.time() - started) * 1000,
        }
        self._csv_writer.writerow(row)
        self._csv_file.flush()

    def _log_pool_summaries(self) -> None:
        for pair in self.pairs:
            logger.info(
                "[%s] Pool summary: %s",
                pair.name,
                " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.quote_symbol}/WETH"
                    for p in pair.uni.pool_summary()
                ),
            )

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:
                pass

    async def _close(self) -> None:
        if self._full_refresh_task and not self._full_refresh_task.done():
            self._full_refresh_task.cancel()
        await asyncio.gather(*(pair.native.close() for pair in self.pairs), return_exceptions=True)
        if self._csv_file:
            self._csv_file.close()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Shadow monitor for router/split callback")
    parser.add_argument(
        "--pair",
        choices=[cfg["name"] for cfg in CALLBACK_PAIR_CONFIGS],
        help="Optional single pair to monitor.",
    )
    parser.add_argument(
        "--directions",
        nargs="+",
        default=["buy_native_sell_uni_split"],
        choices=["buy_native_sell_uni_split", "buy_uni_split_sell_native"],
    )
    parser.add_argument("--pre-block-seconds", type=float, default=7.0)
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--full-refresh-seconds", type=float, default=120.0)
    parser.add_argument("--gas-limit", type=int, default=CALLBACK_GAS_LIMIT)
    parser.add_argument("--min-profit-quote", type=float, default=0.0)
    parser.add_argument("--csv-path", default="")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    log_path = _setup_logging(args.log_level)
    logger.info("log: %s", log_path)
    raise SystemExit(asyncio.run(CallbackRouterShadowMonitor(args).run()))


if __name__ == "__main__":
    main()
