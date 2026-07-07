"""
dry_run.py - Local simulation mode: monitor prices and compute MEV without executing.

Runs the full detection + evaluation pipeline:
  Phase 1  quick_screen()              in-memory, every tick
  Phase 2  find_best_opportunity()     in-memory, every tick
  Phase 3  MEVCalculator.evaluate()    HTTP firm-quote + MEV math

Phase 4 (TradeExecutor / Flashbots) is intentionally skipped.
No wallet funds, no on-chain transactions, no gas costs.

Logs are written to:
  archive/dry_run_YYYYMMDD_HHMMSS.log   (timestamped per run)
  archive/dry_run_latest.log            (symlink to most recent)

Usage:
  python dry_run.py
  python dry_run.py --no-eval      # skip firm-quote fetching (prices only)
"""

import argparse
import asyncio
import logging
import logging.handlers
import os
import signal
import sys
import time
from datetime import datetime
from typing import Optional, Tuple

from eth_account import Account
from web3 import Web3

from config.settings import (
    ETH_RPC_HTTP, ETH_RPC_WS,
    PRIVATE_KEY, FLASHBOTS_SIGNING_KEY,
    PRIORITY_FEE_GWEI, ORDERBOOK_POLL_INTERVAL,
    MAX_GAS_PRICE_GWEI,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.mev_calculator import MEVCalculator, ProfitResult
from optimizer.opportunity_detector import OpportunityDetector

ARCHIVE_DIR = "archive"


# ─── Logging setup ────────────────────────────────────────────────────────────

def _setup_logging() -> str:
    """Configure logging to both console and archive file. Returns log file path."""
    os.makedirs(ARCHIVE_DIR, exist_ok=True)

    stamp    = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(ARCHIVE_DIR, f"dry_run_{stamp}.log")

    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Console — INFO and above
    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    # Archive file — DEBUG and above (captures everything)
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    root.addHandler(fh)

    # Symlink archive/dry_run_latest.log → current file
    latest = os.path.join(ARCHIVE_DIR, "dry_run_latest.log")
    try:
        if os.path.islink(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass  # symlinks not supported on all platforms

    return log_path


logger = logging.getLogger(__name__)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _taker_address() -> str:
    """Derive wallet address from PRIVATE_KEY (no funds needed for dry run)."""
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> Tuple[float, float]:
    """
    Returns (gas_price_gwei, eth_price_usdt).
    Uses same maxFeePerGas formula as FlashbotsClient.get_gas_params().
    """
    block    = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee  = 2 * base_fee + priority
    gas_gwei = max_fee / 1e9
    if gas_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={gas_gwei:.2f}gwei "
            f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )

    eth_usdt = uni.get_spot_price()
    if eth_usdt <= 0:
        raise ValueError("Uniswap spot price not available yet")

    return gas_gwei, eth_usdt


# ─── Dry-run monitor ──────────────────────────────────────────────────────────

class DryRunMonitor:
    """
    Runs the monitoring + MEV pipeline without executing any trades.

    Args:
        eval_mode: if False, skips firm-quote requests (prices only).
    """

    def __init__(self, eval_mode: bool = True):
        self._native   = NativeRFQClient()
        self._uni      = UniswapV3Monitor(ETH_RPC_HTTP, ETH_RPC_WS)
        self._detector = OpportunityDetector(self._native, self._uni)
        self._calc     = MEVCalculator(self._native, self._uni)
        self._w3       = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self._taker    = _taker_address()
        self._eval     = eval_mode
        self._stop     = asyncio.Event()

        # Counters
        self._n_ticks   = 0
        self._n_opps    = 0
        self._n_evals   = 0
        self._n_profit  = 0
        self._start     = time.time()

    # ── Entry ─────────────────────────────────────────────────────────────────

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._shutdown)

        logger.info("=" * 65)
        logger.info("DRY RUN MODE  —  no on-chain execution")
        logger.info(f"  Taker (firm-quote from_address) : {self._taker}")
        logger.info(f"  Eval mode (firm-quote enabled)  : {self._eval}")
        logger.info(f"  Poll interval                   : {ORDERBOOK_POLL_INTERVAL}s")
        logger.info("=" * 65)

        logger.info("Fetching initial Uniswap pool states…")
        await self._uni.initialize()
        logger.info("Pools ready.")
        logger.info(
            "Pool summary: " +
            " | ".join(
                f"{p['name']}=${p['price']:.2f}"
                for p in self._uni.pool_summary()
            )
        )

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
            self._log_summary()

    def _shutdown(self) -> None:
        logger.info("Shutdown requested.")
        self._stop.set()
        for t in asyncio.all_tasks():
            t.cancel()

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def _main_loop(self) -> None:
        SUMMARY_INTERVAL = 60.0
        last_summary = time.time()

        while not self._stop.is_set():
            t0 = time.time()

            try:
                await self._tick()
            except Exception as e:
                logger.error(f"Tick error: {e}", exc_info=True)

            now = time.time()
            if now - last_summary >= SUMMARY_INTERVAL:
                self._log_summary()
                last_summary = now

            sleep = max(0.0, ORDERBOOK_POLL_INTERVAL - (now - t0))
            await asyncio.sleep(sleep)

    # ── Tick ──────────────────────────────────────────────────────────────────

    async def _tick(self) -> None:
        self._n_ticks += 1

        # ── Current prices ────────────────────────────────────────────────────
        ob       = self._native.orderbook
        uni_spot = self._uni.get_spot_price()

        if ob is None or uni_spot <= 0:
            logger.debug("Waiting for data (orderbook or Uniswap not ready yet)")
            return

        native_bid = ob.best_sell_price()
        native_ask = ob.best_buy_price()

        spread_a = (uni_spot - native_ask) / uni_spot * 10_000 if native_ask > 0 else 0
        spread_b = (native_bid - uni_spot) / uni_spot * 10_000 if native_bid > 0 else 0

        logger.debug(
            f"[TICK #{self._n_ticks}] "
            f"uni={uni_spot:.2f} | "
            f"native_bid={native_bid:.2f} | native_ask={native_ask:.2f} | "
            f"spreadA={spread_a:+.1f}bps | spreadB={spread_b:+.1f}bps"
        )

        # ── Gas + cost estimate ───────────────────────────────────────────────
        try:
            gas_gwei, eth_usdt = _gas_and_eth_price(self._w3, self._uni)
        except Exception as e:
            logger.debug(f"Gas fetch failed: {e}")
            return

        gas_cost_usdt = MEVCalculator.estimate_gas_cost_usdt(gas_gwei, eth_usdt)

        # ── Phase 1 + 2: detect ───────────────────────────────────────────────
        opp = self._detector.detect(gas_cost_usdt)

        if opp is None:
            return

        self._n_opps += 1
        logger.info(
            f"[OPPORTUNITY #{self._n_opps}] "
            f"direction={opp.direction} | "
            f"size={opp.size_weth:.4f} WETH | "
            f"native_vwap={opp.native_vwap:.2f} | "
            f"uni_vwap={opp.uni_vwap:.2f} | "
            f"spread={opp.spread_bps:.1f}bps | "
            f"est_profit=${opp.estimated_profit_usdt:.2f} | "
            f"gas=${gas_cost_usdt:.2f} | "
            f"gas_gwei={gas_gwei:.2f}"
        )

        if not self._eval:
            logger.info("[DRY_RUN] eval_mode=False — skipping firm-quote fetch")
            return

        # ── Phase 3: firm-quote + MEV calculation ─────────────────────────────
        self._n_evals += 1
        t_eval = time.time()

        eval_result = await self._evaluate(opp.direction, opp.size_weth, gas_gwei)
        eval_ms = (time.time() - t_eval) * 1000

        if eval_result is None:
            logger.warning("[MEV] Firm-quote fetch failed — skipping")
            return

        pr, fq = eval_result

        # Log firm-quote details
        logger.info(
            f"[FIRM_QUOTE] "
            f"router={fq.router} | "
            f"in={fq.amount_in_human:.4f} {_token_sym(fq.token_in)} | "
            f"out={fq.amount_out_human:.4f} {_token_sym(fq.token_out)} | "
            f"expiry={fq.expiry} | "
            f"fetch_ms={eval_ms:.0f}"
        )

        # Log per-pool allocation
        if pr.uni_alloc_detail:
            alloc_str = " | ".join(
                f"{name}={v['weth']:.3f}W({v['pct']:.0f}%)"
                for name, v in pr.uni_alloc_detail.items()
                if v["weth"] > 0
            )
            logger.info(f"[ALLOC]     {alloc_str}")

        # Log exact profit breakdown
        logger.info(
            f"[MEV #{self._n_evals}] "
            f"direction={pr.direction} | "
            f"size={pr.size_weth:.4f}W | "
            f"native_px={pr.native_effective_price:.2f} | "
            f"uni_px={pr.uni_effective_price:.2f} | "
            f"gross=${pr.gross_profit_usdt:.2f} | "
            f"flash_fee=${pr.flash_premium_usdt:.2f} | "
            f"gas=${pr.gas_cost_usdt:.2f} | "
            f"net=${pr.net_profit_usdt:.2f} | "
            f"profitable={pr.is_profitable}"
        )

        if pr.is_profitable:
            self._n_profit += 1
            logger.info(
                f"[DRY_RUN ✓] Would execute — net=${pr.net_profit_usdt:.2f} "
                f"SKIPPED (dry run mode)"
            )
        else:
            logger.info(
                f"[DRY_RUN ✗] Not profitable after firm-quote — "
                f"net=${pr.net_profit_usdt:.2f}"
            )

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _evaluate(
        self, direction: str, size_weth: float, gas_gwei: float
    ) -> Optional[Tuple[ProfitResult, FirmQuote]]:
        try:
            return await self._calc.evaluate(direction, size_weth, self._taker, gas_gwei)
        except Exception as e:
            logger.warning(f"evaluate() error: {e}")
            return None

    def _log_summary(self) -> None:
        uptime = time.time() - self._start
        logger.info(
            f"[SUMMARY] uptime={uptime/60:.1f}min | "
            f"ticks={self._n_ticks} | "
            f"opportunities={self._n_opps} | "
            f"evaluations={self._n_evals} | "
            f"profitable={self._n_profit}"
        )


# ─── Token symbol helper ──────────────────────────────────────────────────────

def _token_sym(address: str) -> str:
    from config.settings import WETH_ADDRESS, USDT_ADDRESS
    a = address.lower()
    if a == WETH_ADDRESS.lower():
        return "WETH"
    if a == USDT_ADDRESS.lower():
        return "USDT"
    return address[:8] + "…"


# ─── Entry ────────────────────────────────────────────────────────────────────

async def _async_main(eval_mode: bool) -> None:
    monitor = DryRunMonitor(eval_mode=eval_mode)
    await monitor.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Dry-run arbitrage monitor")
    parser.add_argument(
        "--no-eval", action="store_true",
        help="Skip firm-quote fetching — prices and opportunities only"
    )
    args = parser.parse_args()

    log_path = _setup_logging()
    logger.info(f"Log file: {log_path}")

    asyncio.run(_async_main(eval_mode=not args.no_eval))


if __name__ == "__main__":
    main()
