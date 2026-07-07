"""
morpho_native_univ3_weth_usdc_monitor.py

Independent live/dry monitor for:
  - Morpho Blue flash liquidity
  - Native RFQ WETH/USDC firm quote
  - direct Uniswap V3 WETH/USDC two-pool split execution

This does not share execution code with callback or multi-leg aggregator.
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
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from eth_account import Account
from web3 import Web3

from config.settings import (
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS,
    MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT,
    MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT,
    ORDERBOOK_POLL_INTERVAL,
    PRIVATE_KEY,
    UNISWAP_WETH_USDC_POOLS,
    USDC_ADDRESS,
    USDC_DECIMALS,
)
from executor.flashbots_client import FlashbotsClient
from executor.morpho_native_univ3_weth_usdc_executor import (
    MorphoNativeUniV3WethUsdcExecutor,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.morpho_native_univ3_weth_usdc_calculator import (
    MULTIPLIERS,
    MorphoNativeUniV3Base,
    MorphoNativeUniV3Result,
    MorphoNativeUniV3WethUsdcCalculator,
)

logger = logging.getLogger(__name__)


@dataclass
class Stats:
    start_time: float = field(default_factory=time.time)
    cycles: int = 0
    base_candidates: int = 0
    exact_quotes: int = 0
    eth_call_ok: int = 0
    eth_call_errors: int = 0
    flashbots_ok: int = 0
    flashbots_errors: int = 0
    submissions: int = 0
    inclusions: int = 0
    misses: int = 0
    no_base: int = 0

    def log(self) -> None:
        uptime = (time.time() - self.start_time) / 60
        logger.info(
            f"[STATS] uptime={uptime:.1f}m cycles={self.cycles} "
            f"base={self.base_candidates} exact={self.exact_quotes} "
            f"ethOk={self.eth_call_ok} ethErr={self.eth_call_errors} "
            f"fbOk={self.flashbots_ok} fbErr={self.flashbots_errors} "
            f"submit={self.submissions} included={self.inclusions} missed={self.misses} "
            f"noBase={self.no_base}"
        )


def _setup_logging(level: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/morpho_native_univ3_weth_usdc_monitor_{stamp}.log"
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
    latest = "logs/morpho_native_univ3_weth_usdc_monitor_latest.log"
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass
    return log_path


def _wallet_address() -> str:
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _gas_price_gwei(w3: Web3, priority_fee_gwei: float) -> float:
    block = w3.eth.get_block("latest")
    return (2 * block["baseFeePerGas"] + Web3.to_wei(priority_fee_gwei, "gwei")) / 1e9


class MorphoNativeUniV3WethUsdcMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.wallet = _wallet_address()
        self.contract_addr = args.contract or MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT
        self.taker = Web3.to_checksum_address(self.contract_addr or args.taker or self.wallet)
        self.native = NativeRFQClient(
            quote_address=USDC_ADDRESS,
            quote_symbol="USDC",
            quote_decimals=USDC_DECIMALS,
        )
        self.uni = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=UNISWAP_WETH_USDC_POOLS,
            quote_address=USDC_ADDRESS,
            quote_symbol="USDC",
            quote_decimals=USDC_DECIMALS,
        )
        self.flashbots: Optional[FlashbotsClient] = None
        self.executor: Optional[MorphoNativeUniV3WethUsdcExecutor] = None
        self.calculator: Optional[MorphoNativeUniV3WethUsdcCalculator] = None
        self.stats = Stats()
        self.stop = asyncio.Event()
        self._local_rpc = self._is_local_rpc(ETH_RPC_HTTP)
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None

    async def run(self) -> int:
        self._install_signal_handlers()
        logger.info("=" * 78)
        logger.info("MORPHO NATIVE UNIV3 WETH/USDC MONITOR")
        logger.info(f"  wallet          : {self.wallet}")
        logger.info(f"  contract        : {self.contract_addr or '<missing>'}")
        logger.info(f"  taker           : {self.taker}")
        logger.info(f"  submit          : {self.args.submit}")
        logger.info(f"  simulate        : {self.args.simulate}")
        logger.info(f"  multipliers     : {self.args.multipliers}")
        logger.info(f"  screen gas units: {self.args.screen_gas_units}")
        logger.info(f"  tx gas limit    : {self.args.tx_gas_limit}")
        logger.info(f"  full refresh s  : {self.args.full_refresh_seconds}")
        logger.info(f"  csv             : {self.args.csv_path}")
        logger.info("=" * 78)

        if self.args.submit and self._local_rpc:
            logger.error("--submit is not allowed with local/fork RPC")
            return 2
        if (self.args.simulate != "none" or self.args.submit) and not self.contract_addr:
            logger.error("Missing MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS or --contract")
            return 3
        if self.args.simulate != "none" or self.args.submit:
            self.flashbots = FlashbotsClient()
            self.executor = MorphoNativeUniV3WethUsdcExecutor(
                self.flashbots,
                Web3.to_checksum_address(self.contract_addr),
            )
        self.calculator = MorphoNativeUniV3WethUsdcCalculator(
            self.native,
            self.uni,
            self.taker,
        )

        try:
            await self.uni.initialize()
            self._last_full_refresh = time.time()
            if self.args.mode == "block":
                await self._block_loop()
            else:
                await self._fixed_loop()
            return 0
        finally:
            if self._full_refresh_task and not self._full_refresh_task.done():
                self._full_refresh_task.cancel()
            await self.native.close()
            self.stats.log()

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:
                pass

    async def _block_loop(self) -> None:
        last_block = 0
        while not self.stop.is_set():
            try:
                block = await asyncio.to_thread(self.w3.eth.get_block, "latest")
                block_number = int(block["number"])
            except Exception as e:
                logger.warning(f"[RPC] get latest block failed: {e}")
                await asyncio.sleep(self.args.block_poll_seconds)
                continue
            if block_number <= last_block:
                await asyncio.sleep(self.args.block_poll_seconds)
                continue
            last_block = block_number
            delay = max(0.0, self.args.block_seconds - self.args.pre_block_seconds)
            await asyncio.sleep(delay)
            await self._cycle(block_number, block_number + 1)
            if self._max_cycles_reached():
                break

    async def _fixed_loop(self) -> None:
        while not self.stop.is_set():
            block_number = await asyncio.to_thread(lambda: self.w3.eth.block_number)
            await self._cycle(block_number, block_number + 1)
            if self._max_cycles_reached():
                break
            await asyncio.sleep(self.args.interval_seconds)

    def _max_cycles_reached(self) -> bool:
        return self.args.max_cycles > 0 and self.stats.cycles >= self.args.max_cycles

    async def _cycle(self, observed_block: int, target_block: int) -> None:
        assert self.calculator is not None
        self.stats.cycles += 1
        started = time.time()
        try:
            await self._maybe_full_refresh()
            await self.native.update_orderbook()
            await self.uni.refresh_light_state()
            gas_gwei = _gas_price_gwei(self.w3, self.args.priority_fee_gwei)
            eth_price_usdc = self.uni.get_spot_price()
            bases = self.calculator.find_base_candidates(
                gas_gwei,
                eth_price_usdc,
                max_weth=self.args.max_weth,
                step_weth=self.args.step_weth,
            )
            if not bases:
                self.stats.no_base += 1
                logger.info("[NO BASE] no local Native/UniV3 WETH-USDC candidate")
                return
            self.stats.base_candidates += len(bases)
            for base in bases:
                logger.info(
                    f"[BASE] dir={base.direction} sizeW={base.base_size_weth:.6f} "
                    f"sizeUSDC={base.base_size_usdc:.2f} est={base.estimated_profit:.8f} "
                    f"{base.profit_symbol} native={base.native_vwap:.2f} uni={base.uni_vwap:.2f}"
                )

            exact_results = await self._evaluate_exact(bases, gas_gwei, eth_price_usdc)
            if not exact_results:
                logger.info("[NO EXACT] no multiplier survived Native/UniV3 exact evaluation")
                return
            best = max(exact_results, key=lambda r: r.net_profit)
            logger.warning(
                f"[BEST EXACT] dir={best.direction} flash={best.flash_amount_human:.8f} "
                f"{'WETH' if best.profit_symbol == 'WETH' else 'USDC'} "
                f"legs={len(best.uni_legs)} gross={best.gross_profit:.8f} "
                f"gas={best.gas_cost_profit:.8f} bribe={best.coinbase_bribe_profit:.8f} "
                f"net={best.net_profit:.8f} {best.profit_symbol}"
            )

            if self.args.same_nonce_size_variants and self.args.submit:
                selected = self._select_same_nonce_variants(exact_results)
                rows = [(result, self._row(result, observed_block, target_block)) for result in selected]
                ready: list[tuple[MorphoNativeUniV3Result, dict]] = []
                for result, row in rows:
                    sim_result = result
                    if self.args.simulate != "none":
                        sim_result = await self._simulate(result, row, target_block)
                    if (
                        sim_result is not None
                        and (self.args.simulate == "none" or row.get("simulation_ok") is True)
                        and sim_result.net_profit >= self.args.min_live_profit
                    ):
                        ready.append((sim_result, row))
                if ready:
                    await self._submit_same_nonce_variants(ready, target_block)
                for _, row in rows:
                    self._write_csv_row(row)
            else:
                row = self._row(best, observed_block, target_block)
                if self.args.simulate != "none":
                    best = await self._simulate(best, row, target_block)
                if self.args.submit and best is not None and row.get("simulation_ok") is True:
                    await self._submit(best, row, target_block)
                self._write_csv_row(row)
        except Exception as e:
            logger.warning(f"[CYCLE ERROR] {e}", exc_info=True)
        finally:
            logger.info(f"[CYCLE {self.stats.cycles}] done in {(time.time() - started) * 1000:.0f}ms")
            if self.stats.cycles % self.args.stats_every == 0:
                self.stats.log()

    async def _maybe_full_refresh(self) -> None:
        if self.args.full_refresh_seconds <= 0:
            return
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
            await self.uni.refresh_full_state(reason="morpho-univ3-periodic")
            logger.info("[FULL_REFRESH] completed in %.0fms", (time.time() - started) * 1000)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[FULL_REFRESH ERROR] %s", exc)

    async def _evaluate_exact(
        self,
        bases: list[MorphoNativeUniV3Base],
        gas_gwei: float,
        eth_price_usdc: float,
    ) -> list[MorphoNativeUniV3Result]:
        assert self.calculator is not None
        out: list[MorphoNativeUniV3Result] = []
        for base in bases:
            for mult in self.args.multipliers:
                try:
                    result = await self.calculator.evaluate_multiplier(
                        base,
                        mult,
                        gas_gwei,
                        eth_price_usdc,
                        desired_net_profit=self.args.min_live_profit,
                        screen_gas_units=self.args.screen_gas_units,
                        uni_slippage_bps=self.args.uni_slippage_bps,
                    )
                except Exception as e:
                    logger.info(f"[EXACT SKIP] dir={base.direction} mult={mult}: {e}")
                    continue
                if result is None:
                    continue
                result.metadata["multiplier"] = mult
                self.stats.exact_quotes += 1
                logger.info(
                    f"[EXACT] dir={result.direction} mult={mult} "
                    f"flash={result.flash_amount_human:.8f} legs={len(result.uni_legs)} "
                    f"gross={result.gross_profit:.8f} net={result.net_profit:.8f} "
                    f"{result.profit_symbol} route={self._leg_summary(result)}"
                )
                if result.net_profit >= self.args.min_sim_profit:
                    out.append(result)
        return out

    def _select_same_nonce_variants(
        self,
        results: list[MorphoNativeUniV3Result],
    ) -> list[MorphoNativeUniV3Result]:
        best = max(results, key=lambda r: r.net_profit)
        selected = [
            result
            for result in results
            if result.direction == best.direction and result.profit_symbol == best.profit_symbol
        ]
        selected = sorted(selected, key=lambda r: r.flash_amount_human, reverse=True)
        max_variants = max(1, len(self.args.multipliers))
        selected = selected[:max_variants]
        logger.warning(
            "[MORPHO UNIV3 SAME NONCE VARIANTS READY] targetVariants=%d direction=%s sizes=%s nets=%s",
            len(selected),
            best.direction,
            ",".join(f"{r.flash_amount_human:.8f}" for r in selected),
            ",".join(f"{r.net_profit:.8f}" for r in selected),
        )
        return selected

    async def _simulate(
        self,
        result: MorphoNativeUniV3Result,
        row: dict,
        target_block: int,
    ) -> Optional[MorphoNativeUniV3Result]:
        if self.executor is None or self.flashbots is None:
            row["simulation_ok"] = False
            row["simulation_error"] = "executor not initialized"
            return None
        try:
            sim = await asyncio.to_thread(self.executor.eth_call, result, self.wallet)
            self.stats.eth_call_ok += 1
            row["eth_call_ok"] = True
            row["eth_call_elapsed_ms"] = round(sim["elapsed_ms"], 2)
            row["eth_call_gas_estimate"] = sim.get("gas_estimate") or ""
        except Exception as e:
            self.stats.eth_call_errors += 1
            row["eth_call_ok"] = False
            row["simulation_ok"] = False
            row["simulation_error"] = str(e)
            logger.warning(f"[ETH_CALL ERROR] {e}")
            return None

        if self.args.skip_bundle_sim:
            row["flashbots_ok"] = "skipped"
            row["flashbots_total_gas_used"] = ""
            row["flashbots_relay"] = ""
            row["simulation_ok"] = True
            row["simulation_error"] = ""
            logger.info(
                "[BUNDLE SIM SKIPPED] eth_call ok; submitting directly if live gates pass"
            )
            return result

        try:
            gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
            tx = self.executor.build_tx(
                result,
                gas_params=gas_params,
                gas_limit=self.args.tx_gas_limit,
            )
            raw_tx = self.flashbots.sign_transaction(tx)
            row["tx_hash"] = Web3.keccak(raw_tx).hex()
            fb = await self.flashbots.simulate_bundle_async([raw_tx], target_block)
            self.stats.flashbots_ok += 1
            row["flashbots_ok"] = True
            row["flashbots_total_gas_used"] = fb.get("totalGasUsed", "")
            row["flashbots_relay"] = fb.get("_relay", "")
            row["simulation_ok"] = True
            return result
        except Exception as e:
            self.stats.flashbots_errors += 1
            row["flashbots_ok"] = False
            row["simulation_ok"] = False
            row["simulation_error"] = str(e)
            logger.warning(f"[FLASHBOTS SIM ERROR] {e}")
            return None

    async def _submit(self, result: MorphoNativeUniV3Result, row: dict, target_block: int) -> None:
        assert self.flashbots is not None and self.executor is not None
        if result.net_profit < self.args.min_live_profit:
            row["submit_status"] = "blocked: below min live"
            return
        gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
        tx = self.executor.build_tx(
            result,
            gas_params=gas_params,
            gas_limit=self.args.tx_gas_limit,
        )
        raw_tx = self.flashbots.sign_transaction(tx)
        self.stats.submissions += 1
        row["tx_hash"] = Web3.keccak(raw_tx).hex()
        row["submit_status"] = f"scheduled: target {target_block}"
        included = await self.flashbots.send_bundle_once_and_wait([raw_tx], target_block)
        if included:
            self.stats.inclusions += 1
            row["submit_status"] = "included"
        else:
            self.stats.misses += 1
            row["submit_status"] = "missed"

    async def _submit_same_nonce_variants(
        self,
        ready: list[tuple[MorphoNativeUniV3Result, dict]],
        target_block: int,
    ) -> None:
        assert self.flashbots is not None and self.executor is not None
        gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
        nonce = self.flashbots.w3.eth.get_transaction_count(self.flashbots.account.address, "pending")
        signed: list[tuple[MorphoNativeUniV3Result, dict, bytes]] = []
        for result, row in ready:
            try:
                tx = self.executor.build_tx(
                    result,
                    nonce=nonce,
                    gas_params=gas_params,
                    gas_limit=self.args.tx_gas_limit,
                )
                raw_tx = self.flashbots.sign_transaction(tx)
            except Exception as e:
                row["submit_status"] = f"blocked: sign/build error: {e}"
                logger.warning(
                    "[MORPHO UNIV3 VARIANT BUILD ERROR] dir=%s size=%.8f err=%s",
                    result.direction,
                    result.flash_amount_human,
                    e,
                )
                continue
            row["tx_hash"] = Web3.keccak(raw_tx).hex()
            signed.append((result, row, raw_tx))

        if not signed:
            return

        logger.warning(
            "[MORPHO UNIV3 SAME NONCE VARIANTS SUBMIT] target=%d nonce=%d variants=%d sizes=%s nets=%s",
            target_block,
            nonce,
            len(signed),
            ",".join(f"{result.flash_amount_human:.8f}" for result, _, _ in signed),
            ",".join(f"{result.net_profit:.8f}" for result, _, _ in signed),
        )
        self.stats.submissions += len(signed)
        results = await asyncio.gather(
            *[
                self.flashbots.send_bundle_once_and_wait([raw_tx], target_block)
                for _, _, raw_tx in signed
            ],
            return_exceptions=True,
        )
        for (result, row, raw_tx), item in zip(signed, results):
            tx_hash = Web3.keccak(raw_tx).hex()
            if isinstance(item, Exception):
                self.stats.misses += 1
                row["submit_status"] = f"error: {item}"
                logger.warning(
                    "[MORPHO UNIV3 VARIANT SUBMIT ERROR] dir=%s size=%.8f txHash=%s err=%s",
                    result.direction,
                    result.flash_amount_human,
                    tx_hash,
                    item,
                )
            elif item:
                self.stats.inclusions += 1
                row["submit_status"] = "included"
            else:
                self.stats.misses += 1
                row["submit_status"] = "missed"

    def _row(self, result: MorphoNativeUniV3Result, observed_block: int, target_block: int) -> dict:
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "observed_block": observed_block,
            "target_block": target_block,
            "direction": result.direction,
            "multiplier": result.metadata.get("multiplier", ""),
            "flash_token": result.flash_token,
            "flash_amount_raw": result.flash_amount_raw,
            "flash_amount_human": result.flash_amount_human,
            "profit_symbol": result.profit_symbol,
            "gross_profit": result.gross_profit,
            "gas_cost_profit": result.gas_cost_profit,
            "bribe_profit": result.coinbase_bribe_profit,
            "net_profit": result.net_profit,
            "min_profit_raw": result.min_profit_raw,
            "coinbase_bribe_wei": result.coinbase_bribe_wei,
            "native_router": result.native_firm_quote.router,
            "native_in": result.native_firm_quote.amount_in_human,
            "native_out": result.native_firm_quote.amount_out_human,
            "min_native_out_raw": result.min_native_amount_out_raw,
            "uni_leg_count": len(result.uni_legs),
            "uni_route": self._leg_summary(result),
            "uni_input_raw": result.metadata.get("uni_input_raw", ""),
            "uni_expected_out_raw": result.metadata.get("uni_expected_out_raw", ""),
            "min_uni_out_raw": result.min_uni_amount_out_raw,
            "screen_gas_units": self.args.screen_gas_units,
            "tx_gas_limit": self.args.tx_gas_limit,
            "eth_call_ok": "",
            "eth_call_elapsed_ms": "",
            "eth_call_gas_estimate": "",
            "flashbots_ok": "",
            "flashbots_total_gas_used": "",
            "flashbots_relay": "",
            "simulation_ok": "",
            "simulation_error": "",
            "tx_hash": "",
            "submit_status": "not_submitted",
        }

    @staticmethod
    def _leg_summary(result: MorphoNativeUniV3Result) -> str:
        parts = []
        for leg in result.uni_legs:
            parts.append(
                f"{leg.pool_name}:{leg.amount_in_human:.8f}->{leg.expected_out_human:.8f}"
            )
        return "|".join(parts)

    def _write_csv_row(self, row: dict) -> None:
        if not self.args.csv_path:
            return
        os.makedirs(os.path.dirname(self.args.csv_path) or ".", exist_ok=True)
        exists = os.path.exists(self.args.csv_path)
        with open(self.args.csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(row.keys()))
            if not exists:
                writer.writeheader()
            writer.writerow(row)

    @staticmethod
    def _is_local_rpc(url: str) -> bool:
        host = urlparse(url).hostname or ""
        return host in {"127.0.0.1", "localhost", "::1"}


def _parse_multipliers(text: str) -> list[float]:
    return [float(x.strip()) for x in text.split(",") if x.strip()]


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Morpho Native UniV3 WETH/USDC monitor")
    parser.add_argument("--contract", default="")
    parser.add_argument("--taker", default="")
    parser.add_argument("--mode", choices=["block", "fixed"], default="block")
    parser.add_argument("--simulate", choices=["both", "none"], default="none")
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--pre-block-seconds", type=float, default=4.0)
    parser.add_argument("--block-poll-seconds", type=float, default=0.5)
    parser.add_argument("--interval-seconds", type=float, default=ORDERBOOK_POLL_INTERVAL)
    parser.add_argument("--full-refresh-seconds", type=float, default=120.0)
    parser.add_argument("--max-cycles", type=int, default=0)
    parser.add_argument("--stats-every", type=int, default=10)
    parser.add_argument("--priority-fee-gwei", type=float, default=1.0)
    parser.add_argument("--max-weth", type=float, default=25.0)
    parser.add_argument("--step-weth", type=float, default=0.25)
    parser.add_argument("--multipliers", type=_parse_multipliers, default=MULTIPLIERS)
    parser.add_argument("--screen-gas-units", type=int, default=MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS)
    parser.add_argument("--tx-gas-limit", type=int, default=MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT)
    parser.add_argument("--uni-slippage-bps", type=int, default=0)
    parser.add_argument("--min-sim-profit", type=float, default=0.0)
    parser.add_argument("--min-live-profit", type=float, default=0.0)
    parser.add_argument(
        "--skip-bundle-sim",
        action="store_true",
        help="After eth_call succeeds, skip Flashbots simulation and submit directly.",
    )
    parser.add_argument(
        "--same-nonce-size-variants",
        action="store_true",
        help="Submit profitable multiplier variants as separate one-tx bundles sharing the same nonce.",
    )
    parser.add_argument("--csv-path", default="reports/morpho_native_univ3_weth_usdc_opportunities.csv")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    _setup_logging(args.log_level)
    raise SystemExit(asyncio.run(MorphoNativeUniV3WethUsdcMonitor(args).run()))


if __name__ == "__main__":
    main()
