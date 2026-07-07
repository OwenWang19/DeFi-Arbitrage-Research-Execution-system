"""
monitor.py - Main async event loop for the WETH/USDT arbitrage bot.

Three concurrent asyncio tasks:
  native_poll   NativeRFQClient.poll_forever()      refresh orderbook every 0.5 s
  uni_swaps     UniswapV3Monitor.subscribe_swaps()  WebSocket Swap event listener
  main_loop     _tick() every ORDERBOOK_POLL_INTERVAL

Detection-execution pipeline (every tick):
  Phase 1  OpportunityDetector.quick_screen()          ~0 ms  (in-memory)
  Phase 2  OpportunityDetector.find_best_opportunity()  ~1 ms  (in-memory)
  Phase 3  MEVCalculator.evaluate()                  ~50 ms  (HTTP firm-quote)
  Phase 4  TradeExecutor.execute()                   async   (Flashbots)

At most one execution runs at a time (_exec_lock).
While executing, Phase 1-2 still runs; Phase 3-4 are skipped.
"""

import asyncio
import logging
import logging.handlers
import signal
import sys
import time
from dataclasses import dataclass, field
from typing import Optional, Tuple

from web3 import Web3

from config.settings import (
    ETH_RPC_HTTP, ETH_RPC_WS,
    ARBITRAGE_CONTRACT, PRIORITY_FEE_GWEI,
    ORDERBOOK_POLL_INTERVAL, MAX_GAS_PRICE_GWEI,
)
from executor.flashbots_client import FlashbotsClient
from executor.trade_executor import TradeExecutor
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.mev_calculator import MEVCalculator, ProfitResult
from optimizer.opportunity_detector import OpportunityDetector


# ─── Logging setup ────────────────────────────────────────────────────────────

def _setup_logging(level: str = "INFO") -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(level)

    # Console
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    # Rotating file (10 MB × 5 files)
    fh = logging.handlers.RotatingFileHandler(
        "logs/monitor.log", maxBytes=10 * 1024 * 1024, backupCount=5
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)


logger = logging.getLogger(__name__)


# ─── Statistics ───────────────────────────────────────────────────────────────

@dataclass
class BotStats:
    start_time:         float = field(default_factory=time.time)
    ticks:              int   = 0
    opportunities:      int   = 0
    evaluations:        int   = 0
    skipped_executing:  int   = 0   # ticks skipped because a trade was in flight
    executions:         int   = 0
    inclusions:         int   = 0
    misses:             int   = 0
    total_profit_usdt:  float = 0.0

    def log(self) -> None:
        uptime_h = (time.time() - self.start_time) / 3600
        logger.info(
            f"[Stats] uptime={uptime_h:.2f}h "
            f"ticks={self.ticks} "
            f"opps={self.opportunities} "
            f"evals={self.evaluations} "
            f"execs={self.executions} "
            f"included={self.inclusions} "
            f"missed={self.misses} "
            f"profit=${self.total_profit_usdt:.2f}"
        )


# ─── Monitor ──────────────────────────────────────────────────────────────────

class ArbitrageMonitor:
    """
    Top-level coordinator.  Instantiate and call `await monitor.run()`.
    Handles SIGINT / SIGTERM for clean shutdown.
    """

    def __init__(self):
        # ── Data feeds ────────────────────────────────────────────────────────
        self._native = NativeRFQClient()
        self._uni    = UniswapV3Monitor(ETH_RPC_HTTP, ETH_RPC_WS)

        # ── Strategy ──────────────────────────────────────────────────────────
        self._detector   = OpportunityDetector(self._native, self._uni)
        self._calculator = MEVCalculator(self._native, self._uni)

        # ── Execution ─────────────────────────────────────────────────────────
        self._fb       = FlashbotsClient()
        self._executor = TradeExecutor(self._fb)

        # ── Runtime state ─────────────────────────────────────────────────────
        self._stats     = BotStats()
        self._exec_lock = asyncio.Lock()   # ensures one trade at a time
        self._stop      = asyncio.Event()

    # ── Public entry ──────────────────────────────────────────────────────────

    async def run(self) -> None:
        """Initialize feeds and start the three concurrent tasks."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._on_signal)

        logger.info("=" * 60)
        logger.info("ArbitrageMonitor starting")
        logger.info(f"  Contract : {ARBITRAGE_CONTRACT or '(NOT SET — deploy first!)'}")
        logger.info(f"  Wallet   : {self._fb.account.address}")
        logger.info("=" * 60)

        if not ARBITRAGE_CONTRACT:
            logger.error(
                "ARBITRAGE_CONTRACT_ADDRESS is not set in .env. "
                "Deploy the contract first, then restart."
            )
            return

        logger.info("Fetching initial Uniswap pool states (slot0 + tick structure)…")
        await self._uni.initialize()
        logger.info("Uniswap pools ready. Starting event loop.")

        try:
            await asyncio.gather(
                self._native.poll_forever(ORDERBOOK_POLL_INTERVAL),
                self._uni.subscribe_swaps(),
                self._main_loop(),
            )
        except asyncio.CancelledError:
            pass
        finally:
            await self._native.close()
            self._stats.log()
            logger.info("ArbitrageMonitor stopped.")

    def _on_signal(self) -> None:
        logger.info("Shutdown signal received.")
        self._stop.set()
        for task in asyncio.all_tasks():
            task.cancel()

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def _main_loop(self) -> None:
        STATS_INTERVAL = 60.0
        last_stats = time.time()

        while not self._stop.is_set():
            t0 = time.time()

            try:
                await self._tick()
            except Exception as e:
                logger.error(f"Unexpected tick error: {e}", exc_info=True)

            now = time.time()
            if now - last_stats >= STATS_INTERVAL:
                self._stats.log()
                last_stats = now

            sleep = max(0.0, ORDERBOOK_POLL_INTERVAL - (now - t0))
            await asyncio.sleep(sleep)

    async def _tick(self) -> None:
        self._stats.ticks += 1

        # If a trade is already in flight, skip Phase 3-4 but still run detection
        # so we don't lose the opportunity metrics.
        if self._exec_lock.locked():
            self._stats.skipped_executing += 1

        # ── Gas + ETH price ───────────────────────────────────────────────────
        try:
            gas_gwei, eth_usdt = self._current_gas_and_price()
        except Exception as e:
            logger.debug(f"Gas/price fetch error: {e}")
            return

        gas_cost_usdt = MEVCalculator.estimate_gas_cost_usdt(gas_gwei, eth_usdt)

        # ── Phase 1 + 2: in-memory opportunity detection ──────────────────────
        opp = self._detector.detect(gas_cost_usdt)
        if opp is None:
            return

        self._stats.opportunities += 1
        logger.debug(
            f"Opportunity [{opp.direction}] "
            f"size={opp.size_weth:.4f}W "
            f"est=${opp.estimated_profit_usdt:.2f} "
            f"spread={opp.spread_bps:.1f}bps"
        )

        # If executing, don't fetch a firm quote (it expires in ~15s anyway).
        if self._exec_lock.locked():
            return

        # ── Phase 3: firm quote + exact profit ────────────────────────────────
        self._stats.evaluations += 1
        eval_result = await self._evaluate(opp.direction, opp.size_weth, gas_gwei)
        if eval_result is None:
            return

        profit_result, firm_quote = eval_result

        if not profit_result.is_profitable:
            logger.debug(
                f"Unprofitable after firm quote "
                f"[{profit_result.direction}] "
                f"net=${profit_result.net_profit_usdt:.2f}"
            )
            return

        # ── Phase 4: execute ──────────────────────────────────────────────────
        async with self._exec_lock:
            self._stats.executions += 1
            logger.info(
                f"TRADE [{profit_result.direction}] "
                f"size={profit_result.size_weth:.2f}W "
                f"native@{profit_result.native_effective_price:.2f} "
                f"uni@{profit_result.uni_effective_price:.2f} "
                f"net=${profit_result.net_profit_usdt:.2f}"
            )
            included = await self._executor.execute(profit_result, firm_quote)
            if included:
                self._stats.inclusions += 1
                self._stats.total_profit_usdt += profit_result.net_profit_usdt
                logger.info(
                    f"INCLUDED ✓ profit=${profit_result.net_profit_usdt:.2f} "
                    f"cumulative=${self._stats.total_profit_usdt:.2f}"
                )
            else:
                self._stats.misses += 1

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _current_gas_and_price(self) -> Tuple[float, float]:
        """
        Returns (gas_price_gwei, eth_price_usdt).

        gas_price_gwei mirrors FlashbotsClient.get_gas_params():
          maxFeePerGas = 2 * base_fee + priority_fee
        so the gas cost estimate matches what we'll actually pay.
        """
        block    = self._fb.w3.eth.get_block("latest")
        base_fee = block["baseFeePerGas"]
        priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
        max_fee  = 2 * base_fee + priority
        gas_gwei = max_fee / 1e9
        if gas_gwei > float(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={gas_gwei:.2f}gwei "
                f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )

        eth_usdt = self._uni.get_spot_price()
        if eth_usdt <= 0:
            raise ValueError("Uniswap spot price unavailable")

        return gas_gwei, eth_usdt

    async def _evaluate(
        self,
        direction:  str,
        size_weth:  float,
        gas_gwei:   float,
    ) -> Optional[Tuple[ProfitResult, FirmQuote]]:
        """Fetch firm quote + compute exact profit. Returns (result, quote) or None."""
        try:
            return await self._calculator.evaluate(
                direction, size_weth, ARBITRAGE_CONTRACT, gas_gwei
            )
        except Exception as e:
            logger.warning(f"evaluate() error [{direction}]: {e}")
            return None


# ─── Entry point ──────────────────────────────────────────────────────────────

async def _async_main() -> None:
    _setup_logging()
    monitor = ArbitrageMonitor()
    await monitor.run()


def main() -> None:
    import os
    os.makedirs("logs", exist_ok=True)
    asyncio.run(_async_main())


if __name__ == "__main__":
    main()
