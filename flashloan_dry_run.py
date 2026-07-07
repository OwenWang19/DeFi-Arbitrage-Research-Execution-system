"""
flashloan_dry_run.py - Multi-pair flash-loan dry run.

Watches WETH/USDT and WETH/USDC using CALLBACK_PAIR_CONFIGS, but evaluates
the new generic flash-loan path. It does not submit transactions.

Usage:
  /Users/wangjiashu/quant_env/bin/python flashloan_dry_run.py --no-eval
  /Users/wangjiashu/quant_env/bin/python flashloan_dry_run.py --max-cycles 20
"""

import argparse
import asyncio
import logging
import logging.handlers
import os
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from eth_account import Account
from web3 import Web3

from config.settings import (
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    FLASHLOAN_ARBITRAGE_CONTRACT,
    FLASHLOAN_GAS_LIMIT,
    MAX_GAS_PRICE_GWEI,
    MIN_PROFIT_QUOTE,
    ORDERBOOK_POLL_INTERVAL,
    PRIORITY_FEE_GWEI,
    PRIVATE_KEY,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.flashloan_opportunity_detector import FlashLoanOpportunityDetector
from optimizer.flashloan_profit_calculator import FlashLoanProfitCalculator

logger = logging.getLogger(__name__)


@dataclass
class PairContext:
    name: str
    quote_symbol: str
    native: NativeRFQClient
    uni: UniswapV3Monitor
    detector: FlashLoanOpportunityDetector
    calculator: FlashLoanProfitCalculator


def _setup_logging() -> str:
    os.makedirs("archive", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join("archive", f"flashloan_dry_run_{stamp}.log")
    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    fh = logging.handlers.RotatingFileHandler(
        path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    latest = os.path.join("archive", "flashloan_dry_run_latest.log")
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(path), latest)
    except OSError:
        pass
    return path


def _wallet_address() -> str:
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee = 2 * base_fee + priority
    gas_gwei = max_fee / 1e9
    if gas_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={gas_gwei:.2f}gwei "
            f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )
    eth_price = uni.get_spot_price()
    if eth_price <= 0:
        raise ValueError("Uniswap spot price not available")
    return gas_gwei, eth_price


class FlashLoanDryRun:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.taker = args.taker or FLASHLOAN_ARBITRAGE_CONTRACT or _wallet_address()
        self.stop = asyncio.Event()
        self.pairs = self._build_pairs()
        self.cycles = 0
        self.opportunities = 0
        self.profitable = 0
        self.started = time.time()

    def _build_pairs(self) -> list[PairContext]:
        pairs: list[PairContext] = []
        for cfg in CALLBACK_PAIR_CONFIGS:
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
                PairContext(
                    name=cfg["name"],
                    quote_symbol=cfg["quote_symbol"],
                    native=native,
                    uni=uni,
                    detector=FlashLoanOpportunityDetector(native, uni),
                    calculator=FlashLoanProfitCalculator(
                        native,
                        uni,
                        pair_name=cfg["name"],
                        quote_address=cfg["quote_address"],
                        quote_decimals=cfg["quote_decimals"],
                        quote_symbol=cfg["quote_symbol"],
                    ),
                )
            )
        return pairs

    async def run(self) -> int:
        self._install_signal_handlers()
        logger.info("=" * 70)
        logger.info("FLASHLOAN DRY RUN - no transaction submission")
        logger.info(f"  taker       : {self.taker}")
        logger.info(f"  eval        : {not self.args.no_eval}")
        logger.info(f"  pairs       : {', '.join(p.name for p in self.pairs)}")
        logger.info(f"  flashGas    : {FLASHLOAN_GAS_LIMIT}")
        logger.info(f"  minProfit   : {float(MIN_PROFIT_QUOTE):.2f} quote")
        logger.info("=" * 70)

        for pair in self.pairs:
            logger.info(f"[INIT] {pair.name} Uniswap pools")
            await pair.uni.initialize()

        try:
            while not self.stop.is_set():
                await self._cycle()
                if self.args.max_cycles and self.cycles >= self.args.max_cycles:
                    break
                await asyncio.sleep(max(0.0, self.args.interval))
            return 0
        finally:
            for pair in self.pairs:
                await pair.native.close()
            self._summary()

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:
                pass

    async def _cycle(self) -> None:
        self.cycles += 1
        t0 = time.time()
        for pair in self.pairs:
            try:
                await pair.native.update_orderbook()
                await pair.uni.refresh_light_state()
            except Exception as e:
                logger.warning(f"[{pair.name}] refresh failed: {e}")

        ready_uni = next((p.uni for p in self.pairs if p.uni.is_ready()), self.pairs[0].uni)
        try:
            gas_gwei, eth_quote = _gas_and_eth_price(self.w3, ready_uni)
        except Exception as e:
            logger.warning(f"gas/ETH price unavailable: {e}")
            return

        gas_cost = FlashLoanProfitCalculator.estimate_gas_cost_quote(gas_gwei, eth_quote)
        logger.info(
            f"[CYCLE {self.cycles}] gas={gas_gwei:.2f}gwei eth≈{eth_quote:.2f} "
            f"flashGasCost≈{gas_cost:.2f} quote"
        )

        for pair in self.pairs:
            logger.info(
                f"[{pair.name}] "
                + " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.quote_symbol}/WETH"
                    for p in pair.uni.pool_summary()
                )
            )
            opp = pair.detector.detect(gas_cost)
            if opp is None:
                continue

            self.opportunities += 1
            logger.info(
                f"[OPPORTUNITY] pair={pair.name} dir={opp.direction} "
                f"size={opp.size_weth:.4f}W est={opp.estimated_profit_usdt:.2f} "
                f"{pair.quote_symbol} spread={opp.spread_bps:.1f}bps"
            )
            if self.args.no_eval:
                continue

            result = await pair.calculator.evaluate(
                opp.direction,
                opp.size_weth,
                Web3.to_checksum_address(self.taker),
                gas_gwei,
                eth_quote,
            )
            if result is None:
                continue
            pr, _ = result
            if pr.is_profitable:
                self.profitable += 1

        logger.info(f"[CYCLE {self.cycles}] done in {(time.time() - t0) * 1000:.0f}ms")

    def _summary(self) -> None:
        uptime = (time.time() - self.started) / 60
        logger.info(
            f"[SUMMARY] uptime={uptime:.1f}m cycles={self.cycles} "
            f"opportunities={self.opportunities} profitable={self.profitable}"
        )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--no-eval", action="store_true", help="skip Native firm quotes")
    p.add_argument("--taker", default="", help="override firm quote taker address")
    p.add_argument("--interval", type=float, default=ORDERBOOK_POLL_INTERVAL)
    p.add_argument("--max-cycles", type=int, default=0)
    return p.parse_args()


def main() -> None:
    _setup_logging()
    raise SystemExit(asyncio.run(FlashLoanDryRun(parse_args()).run()))


if __name__ == "__main__":
    main()
