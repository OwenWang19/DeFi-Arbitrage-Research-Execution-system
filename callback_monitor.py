"""
callback_monitor.py - Block-timed callback arbitrage monitor.

This is the continuous version of callback_dry_run.py. It never submits a
transaction by default. It watches block cadence, waits until roughly
`pre_block_seconds` before the next expected block, then captures a fresh Native
orderbook + Uniswap pool snapshot and runs:

  opportunity screen -> Native firm quote -> calldata build -> eth_call
  -> optional Flashbots bundle simulation

Run with the project environment:
  /Users/wangjiashu/quant_env/bin/python callback_monitor.py --contract <callback_contract>
"""

import argparse
import asyncio
import csv
import json
import logging
import logging.handlers
import os
import signal
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from web3 import Web3

from callback_dry_run import (
    _build_calldata,
    _eth_call_simulate,
    _gas_and_eth_price,
    _token_sym,
    _wallet_address,
)
from config.settings import (
    CALLBACK_ARBITRAGE_CONTRACT,
    CALLBACK_GAS_LIMIT,
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MIN_PROFIT_QUOTE,
    WETH_DECIMALS,
)
from executor.callback_trade_executor import CallbackTradeExecutor
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import CallbackOpportunityDetector
from optimizer.callback_opportunity_detector import MIN_SCREEN_SPREAD_BPS
from optimizer.callback_profit_calculator import CallbackProfitCalculator


logger = logging.getLogger(__name__)


CALLBACK_ERROR_SELECTORS = {
    "0x82b42900": "Unauthorized()",
    "0xed3ba6a6": "Reentrant()",
    "0x2083cd40": "InvalidPool()",
    "0xf7a632f5": "InvalidCallback()",
    "0x8713cd57": "InvalidAmountSpecified()",
    "0x203d82d8": "Expired()",
    "0x3d2eb44d": "InvalidETHValue(uint256,uint256)",
    "0x25ab6564": "NativeCallFailed()",
    "0x54a3dcad": "TokenCallFailed(address,bytes)",
    "0x4e88422a": "InsufficientProfit(uint256,uint256)",
    "0xb12d13eb": "ETHTransferFailed()",
    "0x536f6e22": "CoinbaseBribeFailed()",
}


def _describe_revert(exc: Exception) -> str:
    text = str(exc)
    for selector, name in CALLBACK_ERROR_SELECTORS.items():
        if selector in text:
            return f"{name} {text}"
    return text


@dataclass
class PairContext:
    name: str
    quote_symbol: str
    quote_address: str
    quote_decimals: int
    native: NativeRFQClient
    uni: UniswapV3Monitor
    detector: CallbackOpportunityDetector
    calculator: CallbackProfitCalculator


@dataclass
class CallbackMonitorStats:
    start_time: float = field(default_factory=time.time)
    cycles: int = 0
    blocks_seen: int = 0
    opportunities: int = 0
    firm_quotes: int = 0
    eth_call_ok: int = 0
    eth_call_errors: int = 0
    flashbots_ok: int = 0
    flashbots_errors: int = 0
    submissions: int = 0
    inclusions: int = 0
    misses: int = 0
    no_opportunity: int = 0
    full_refreshes: int = 0
    full_refresh_errors: int = 0
    last_block: int = 0

    def log(self) -> None:
        uptime_min = (time.time() - self.start_time) / 60
        logger.info(
            f"[STATS] uptime={uptime_min:.1f}m cycles={self.cycles} "
            f"blocks={self.blocks_seen} opps={self.opportunities} "
            f"firmQuotes={self.firm_quotes} ethCallOk={self.eth_call_ok} "
            f"ethCallErr={self.eth_call_errors} fbOk={self.flashbots_ok} "
            f"fbErr={self.flashbots_errors} submit={self.submissions} "
            f"included={self.inclusions} missed={self.misses} "
            f"fullRefresh={self.full_refreshes} fullRefreshErr={self.full_refresh_errors} "
            f"noOpp={self.no_opportunity} "
            f"lastBlock={self.last_block}"
        )


@dataclass
class PendingSubmit:
    raw_tx: bytes
    pr: object
    csv_row: dict
    target_block: int
    guard_net: float


@dataclass
class CandidateEvaluation:
    csv_row: Optional[dict]
    pending_submit: Optional[PendingSubmit] = None


def _setup_logging(level: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_monitor_{stamp}.log"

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
        log_path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)

    latest = "logs/callback_monitor_latest.log"
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass
    return log_path


class CallbackMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.wallet = _wallet_address()
        self.contract_addr = args.contract or CALLBACK_ARBITRAGE_CONTRACT

        self.pairs = self._build_pairs()
        self.flashbots: Optional[FlashbotsClient] = None
        self.callback_executor: Optional[CallbackTradeExecutor] = None

        self.stats = CallbackMonitorStats()
        self.stop = asyncio.Event()
        self._pools_initialized = False
        self._local_rpc = self._is_local_rpc(ETH_RPC_HTTP)
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None
        self._block_seen_times: dict[int, float] = {}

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
            detector = CallbackOpportunityDetector(native, uni)
            calculator = CallbackProfitCalculator(
                native,
                uni,
                quote_address=cfg["quote_address"],
                quote_decimals=cfg["quote_decimals"],
                quote_symbol=cfg["quote_symbol"],
            )
            pairs.append(
                PairContext(
                    name=cfg["name"],
                    quote_symbol=cfg["quote_symbol"],
                    quote_address=cfg["quote_address"],
                    quote_decimals=cfg["quote_decimals"],
                    native=native,
                    uni=uni,
                    detector=detector,
                    calculator=calculator,
                )
            )
        return pairs

    async def run(self) -> int:
        self._install_signal_handlers()

        logger.info("=" * 72)
        if self.args.submit:
            logger.warning("CALLBACK MONITOR - LIVE SUBMIT ENABLED")
        else:
            logger.info("CALLBACK MONITOR - simulation only, no transaction submission")
        logger.info(f"  wallet        : {self.wallet}")
        logger.info(f"  callback      : {self.contract_addr or '<missing>'}")
        logger.info(f"  rpc           : {ETH_RPC_HTTP}")
        logger.info("  pairs         : " + ", ".join(p.name for p in self.pairs))
        logger.info(f"  mode          : {self.args.mode}")
        logger.info(f"  preBlock      : {self.args.pre_block_seconds:.1f}s")
        logger.info(f"  blockSeconds  : {self.args.block_seconds:.1f}s")
        logger.info(f"  simulate      : {self.args.simulate}")
        logger.info(f"  submit        : {self.args.submit}")
        logger.info(f"  screenGas     : {self.args.screen_gas_limit}")
        logger.info(f"  screenMin     : {self.args.screen_min_profit_quote:.2f} quote")
        logger.info(f"  minFirmSize   : {self.args.min_firm_quote_size_weth:.6f} WETH")
        logger.info(f"  minSim        : {self.args.min_sim_profit_quote:.2f} quote")
        logger.info(f"  minLive       : {self.args.min_live_profit_quote:.2f} quote")
        logger.info(f"  singleSimMin  : {self.args.single_sim_min_net_quote:.2f} quote")
        logger.info(f"  directSubmit  : {self.args.direct_submit_min_net_quote:.2f} quote")
        logger.info(f"  skipBundleSim : {self.args.skip_bundle_sim_after_eth_call}")
        logger.info(f"  csv           : {self.args.csv_path}")
        logger.info(f"  diagnosticCsv : {self.args.diagnostic_csv_path}")
        logger.info(f"  bundleDiag    : {self.args.bundle_diagnostics_dir}")
        logger.info(f"  fullRefresh   : {self.args.full_refresh_seconds:.0f}s")
        logger.info(f"  hotPath       : light slot0/liquidity refresh")
        logger.info("=" * 72)

        if not self.contract_addr or not Web3.is_address(self.contract_addr):
            logger.error(
                "Missing callback contract. Pass --contract <address> or set "
                "CALLBACK_ARBITRAGE_CONTRACT_ADDRESS."
            )
            return 2

        if self.args.submit and self._local_rpc:
            logger.error("--submit is not allowed with local/fork RPC.")
            return 3

        if self._should_flashbots_simulate() and self._local_rpc:
            logger.warning("Local/fork RPC detected; Flashbots simulate will be skipped.")

        if self._needs_flashbots_client():
            self.flashbots = FlashbotsClient()
            self.callback_executor = CallbackTradeExecutor(
                self.flashbots,
                Web3.to_checksum_address(self.contract_addr),
            )

        try:
            await self._run_full_refresh("startup", blocking=True)
            if self.args.mode == "fixed":
                await self._fixed_loop()
            else:
                await self._block_timed_loop()
            return 0
        finally:
            for pair in self.pairs:
                await pair.native.close()
            self.stats.log()
            logger.info("CallbackMonitor stopped.")

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_stop)
            except NotImplementedError:
                pass

    def _request_stop(self) -> None:
        logger.info("Shutdown signal received.")
        self.stop.set()

    async def _block_timed_loop(self) -> None:
        last_block = 0
        while not self.stop.is_set():
            try:
                block = await asyncio.to_thread(self.w3.eth.get_block, "latest")
            except Exception as e:
                logger.warning(f"[RPC ERROR] get_block latest failed: {e}; retrying")
                await asyncio.sleep(max(1.0, self.args.block_poll_seconds))
                continue
            block_number = int(block["number"])
            if block_number <= last_block:
                await asyncio.sleep(self.args.block_poll_seconds)
                continue

            last_block = block_number
            self._block_seen_times[block_number] = time.time()
            self.stats.blocks_seen += 1
            self.stats.last_block = block_number
            self._schedule_full_refresh_if_due(block_number)

            delay = max(0.0, self.args.block_seconds - self.args.pre_block_seconds)
            target_time = time.time() + delay
            logger.info(
                f"[BLOCK] #{block_number} seen; waiting {delay:.1f}s "
                f"to sample near next block -{self.args.pre_block_seconds:.1f}s"
            )

            while not self.stop.is_set() and time.time() < target_time:
                await asyncio.sleep(min(0.25, target_time - time.time()))
            if self.stop.is_set():
                break

            try:
                latest_number = await asyncio.to_thread(lambda: self.w3.eth.block_number)
            except Exception as e:
                logger.warning(f"[RPC ERROR] block_number failed: {e}; retrying next poll")
                continue
            if latest_number != block_number:
                logger.info(
                    f"[SKIP] block advanced to #{latest_number} before target sample time"
                )
                last_block = latest_number - 1
                continue

            await self._cycle(block_number)
            if self._max_cycles_reached():
                break

    async def _fixed_loop(self) -> None:
        while not self.stop.is_set():
            try:
                block_number = await asyncio.to_thread(lambda: self.w3.eth.block_number)
            except Exception as e:
                logger.warning(f"[RPC ERROR] block_number failed: {e}; retrying")
                await asyncio.sleep(max(1.0, self.args.block_poll_seconds))
                continue
            self.stats.last_block = block_number
            await self._cycle(block_number)
            if self._max_cycles_reached():
                break
            await asyncio.sleep(self.args.interval_seconds)

    async def _delayed_full_refresh(self, block_number: int) -> None:
        delay = max(0.0, self.args.full_refresh_offset_seconds)
        logger.info(
            f"[FULL_REFRESH] scheduled after {delay:.1f}s from block #{block_number}"
        )
        await asyncio.sleep(delay)
        if self.stop.is_set():
            return
        await self._run_full_refresh(f"block_{block_number}", blocking=False)

    def _schedule_full_refresh_if_due(self, block_number: int) -> None:
        if self.args.full_refresh_seconds <= 0:
            return
        now = time.time()
        if now - self._last_full_refresh < self.args.full_refresh_seconds:
            return
        if self._full_refresh_task is not None and not self._full_refresh_task.done():
            logger.debug("[FULL_REFRESH] already running; skip schedule")
            return
        self._full_refresh_task = asyncio.create_task(
            self._delayed_full_refresh(block_number)
        )

    async def _run_full_refresh(self, reason: str, blocking: bool) -> None:
        started = time.time()
        label = "blocking" if blocking else "background"
        logger.info(f"[FULL_REFRESH] start reason={reason} mode={label}")
        try:
            for pair in self.pairs:
                logger.info(f"[FULL_REFRESH] pair={pair.name}")
                await pair.uni.refresh_full_state(reason=reason)
            self._pools_initialized = True
            self._last_full_refresh = time.time()
            self.stats.full_refreshes += 1
            logger.info(
                f"[FULL_REFRESH] done reason={reason} elapsed={(time.time() - started) * 1000:.0f}ms"
            )
        except Exception as e:
            self.stats.full_refresh_errors += 1
            logger.warning(f"[FULL_REFRESH] failed reason={reason}: {e}", exc_info=True)

    def _max_cycles_reached(self) -> bool:
        return self.args.max_cycles > 0 and self.stats.cycles >= self.args.max_cycles

    async def _cycle(self, block_number: int) -> None:
        self.stats.cycles += 1
        t0 = time.time()
        logger.info(f"[CYCLE {self.stats.cycles}] sampling at block #{block_number}")

        try:
            csv_row = None
            for pair in self.pairs:
                try:
                    await pair.native.update_orderbook()
                except Exception as e:
                    logger.warning(f"[{pair.name}] Native orderbook unavailable: {e}")

            if self.args.refresh_pools_each_cycle:
                await self._run_full_refresh("cycle", blocking=True)
            elif not self._pools_initialized:
                await self._run_full_refresh("cycle_missing_state", blocking=True)
            else:
                light_t0 = time.time()
                for pair in self.pairs:
                    await pair.uni.refresh_light_state()
                logger.info(
                    f"[HOT_STATE] refreshed slot0/liquidity for {len(self.pairs)} pairs "
                    f"in {(time.time() - light_t0) * 1000:.0f}ms"
                )

            for pair in self.pairs:
                logger.info(
                    f"[{pair.name}] Pool summary: "
                    + " | ".join(
                        f"{p['name']}={p['price']:.2f} {pair.quote_symbol}/WETH"
                        for p in pair.uni.pool_summary()
                    )
                )

            price_uni = next((p.uni for p in self.pairs if p.uni.is_ready()), self.pairs[0].uni)
            gas_gwei, eth_usdt = _gas_and_eth_price(self.w3, price_uni)
            full_gas_cost_quote = CallbackProfitCalculator.estimate_gas_cost_quote(
                gas_gwei,
                eth_usdt,
                CALLBACK_GAS_LIMIT,
            )
            screen_gas_units = max(0, int(self.args.screen_gas_limit))
            screen_gas_cost_quote = CallbackProfitCalculator.estimate_gas_cost_quote(
                gas_gwei,
                eth_usdt,
                screen_gas_units,
            )
            logger.info(
                f"Gas input: costGasPrice={gas_gwei:.2f}gwei eth=${eth_usdt:.2f} "
                f"callbackGas={CALLBACK_GAS_LIMIT} cost≈${full_gas_cost_quote:.2f} "
                f"screenGas={screen_gas_units} screenCost≈${screen_gas_cost_quote:.2f}"
            )

            candidates = []
            for pair in self.pairs:
                if pair.native.orderbook is None or not pair.uni.is_ready():
                    self._record_best_candidate(
                        pair,
                        block_number,
                        screen_gas_cost_quote,
                        False,
                    )
                    continue
                opp_for_pair = pair.detector.detect(
                    screen_gas_cost_quote,
                    min_profit_quote=self.args.screen_min_profit_quote,
                )
                self._record_best_candidate(
                    pair,
                    block_number,
                    screen_gas_cost_quote,
                    opp_for_pair is not None,
                )
                if opp_for_pair is not None:
                    candidates.append((opp_for_pair, pair))

            if not candidates:
                self.stats.no_opportunity += 1
                logger.info("No callback opportunity found in this snapshot.")
                return

            ordered_candidates = sorted(
                candidates,
                key=lambda item: item[0].estimated_profit_quote,
                reverse=True,
            )
            rows_to_write: list[dict] = []
            pending_submits: list[PendingSubmit] = []
            evaluations = await asyncio.gather(
                *[
                    self._evaluate_candidate(
                        block_number,
                        pair,
                        opp,
                        gas_gwei,
                        eth_usdt,
                        screen_gas_units,
                    )
                    for opp, pair in ordered_candidates
                ],
                return_exceptions=True,
            )
            for result in evaluations:
                if isinstance(result, Exception):
                    logger.warning(f"candidate evaluation error: {result}")
                    continue
                if result.csv_row is not None:
                    rows_to_write.append(result.csv_row)
                if result.pending_submit is not None:
                    pending_submits.append(result.pending_submit)

            if pending_submits:
                self._submit_best_for_each_target(pending_submits)

            for row in rows_to_write:
                self._write_csv_row(row)

        except Exception as e:
            logger.warning(f"cycle error: {e}", exc_info=True)
            if csv_row is not None:
                csv_row["cycle_error"] = str(e)
                self._write_csv_row(csv_row)
        finally:
            elapsed_ms = (time.time() - t0) * 1000
            logger.info(f"[CYCLE {self.stats.cycles}] done in {elapsed_ms:.0f}ms")
            if self.stats.cycles % self.args.stats_every == 0:
                self.stats.log()

    def _should_eth_call(self) -> bool:
        return self.args.simulate in ("eth-call", "both", "flashbots")

    def _should_flashbots_simulate(self) -> bool:
        return self.args.simulate in ("flashbots", "both") and not self._local_rpc

    def _needs_flashbots_client(self) -> bool:
        return self._should_flashbots_simulate() or self.args.submit

    async def _evaluate_candidate(
        self,
        block_number: int,
        pair: PairContext,
        opp,
        gas_gwei: float,
        eth_usdt: float,
        screen_gas_units: int,
    ) -> CandidateEvaluation:
        self.stats.opportunities += 1
        logger.info(
            f"[OPPORTUNITY] pair={pair.name} dir={opp.direction} pool={opp.pool_name} "
            f"size={opp.size_weth:.4f}W native={opp.native_vwap:.2f} "
            f"uni={opp.uni_vwap:.2f} {pair.quote_symbol}/WETH "
            f"spread={opp.spread_bps:.1f}bps estNet={opp.estimated_profit_quote:.2f} "
            f"{pair.quote_symbol}"
        )

        if opp.size_weth < self.args.min_firm_quote_size_weth:
            logger.info(
                f"[FIRM_QUOTE SKIP] pair={pair.name} pool={opp.pool_name} "
                f"size={opp.size_weth:.8f}W below "
                f"minFirmSize={self.args.min_firm_quote_size_weth:.8f}W"
            )
            return CandidateEvaluation(csv_row=None)

        eval_result = await pair.calculator.evaluate(
            opp,
            Web3.to_checksum_address(self.contract_addr),
            gas_gwei,
            eth_usdt,
            gas_units=screen_gas_units,
        )
        if eval_result is None:
            logger.warning(
                f"[{pair.name}] Firm quote / exact callback profit evaluation failed."
            )
            return CandidateEvaluation(csv_row=None)

        self.stats.firm_quotes += 1
        pr, fq = eval_result
        csv_row = self._base_csv_row(block_number, pair, opp, pr, fq, calldata_bytes=0)
        logger.info(
            f"[FIRM_QUOTE] pair={pair.name} router={fq.router} "
            f"in={fq.amount_in_human:.6f} {_token_sym(fq.token_in)} "
            f"out={fq.amount_out_human:.6f} {_token_sym(fq.token_out)} "
            f"expiry={fq.expiry} value={fq.value}"
        )
        logger.info(
            f"[EXACT] pair={pair.name} dir={pr.direction} pool={pr.pool_name} "
            f"zeroForOne={pr.zero_for_one} amountSpecified={pr.amount_specified_raw} "
            f"gross={pr.gross_profit_quote:.2f} {pair.quote_symbol} "
            f"gas={pr.gas_cost_quote:.2f} bribe={pr.coinbase_bribe_quote:.2f} "
            f"net={pr.net_profit_quote:.2f} profitable={pr.is_profitable}"
        )

        calldata = _build_calldata(self.w3, self.contract_addr, pr, fq)
        csv_row["calldata_bytes"] = (len(calldata) - 2) // 2
        logger.info(f"[CALLDATA] bytes={(len(calldata)-2)//2} selector={calldata[:10]}")

        if self.args.simulate in ("none", "off"):
            return CandidateEvaluation(csv_row=csv_row)

        if self._should_eth_call():
            try:
                pr = await asyncio.to_thread(
                    self._eth_call_and_reprice,
                    pair,
                    opp,
                    pr,
                    fq,
                    gas_gwei,
                    eth_usdt,
                    csv_row,
                )
                self.stats.eth_call_ok += 1
                calldata = _build_calldata(self.w3, self.contract_addr, pr, fq)
                csv_row["calldata_bytes"] = (len(calldata) - 2) // 2
                self._update_csv_profit_fields(csv_row, pr)
            except Exception as e:
                self.stats.eth_call_errors += 1
                err = _describe_revert(e)
                csv_row["eth_call_ok"] = False
                csv_row["eth_call_error"] = err
                logger.warning(f"[ETH_CALL REVERT/ERROR] pair={pair.name} {err}")
                return CandidateEvaluation(csv_row=csv_row)

        pending_submit = None
        if self.args.submit and (
            self._should_skip_bundle_sim_submit(pr) or self._should_direct_submit(pr)
        ):
            target_block = block_number + 1
            raw_tx = self._build_direct_submit_tx(pr, fq, csv_row)
            if raw_tx is not None:
                guard_net = self._float_or_default(
                    csv_row.get("simulated_net_profit_quote"),
                    pr.net_profit_quote,
                )
                csv_row["submit_status"] = (
                    f"candidate: direct pending best-of-block target {target_block}"
                )
                pending_submit = PendingSubmit(
                    raw_tx=raw_tx,
                    pr=pr,
                    csv_row=csv_row,
                    target_block=target_block,
                    guard_net=guard_net,
                )
        elif self._should_flashbots_simulate():
            target_block = block_number + 1
            raw_tx = await self._flashbots_simulate(
                pair,
                opp,
                pr,
                fq,
                csv_row,
                gas_gwei,
                eth_usdt,
                target_block,
            )
            if self.args.submit and raw_tx is not None:
                guard_net = self._float_or_default(
                    csv_row.get("simulated_net_profit_quote"),
                    pr.net_profit_quote,
                )
                csv_row["submit_status"] = (
                    f"candidate: pending best-of-block target {target_block}"
                )
                pending_submit = PendingSubmit(
                    raw_tx=raw_tx,
                    pr=pr,
                    csv_row=csv_row,
                    target_block=target_block,
                    guard_net=guard_net,
                )

        return CandidateEvaluation(csv_row=csv_row, pending_submit=pending_submit)

    def _should_direct_submit(self, pr) -> bool:
        if self._local_rpc:
            return False
        if self.flashbots is None or self.callback_executor is None:
            return False
        if self.args.direct_submit_min_net_quote <= 0:
            return False
        return pr.net_profit_quote >= self.args.direct_submit_min_net_quote

    def _should_skip_bundle_sim_submit(self, pr) -> bool:
        if not self.args.skip_bundle_sim_after_eth_call:
            return False
        if self._local_rpc:
            return False
        if self.flashbots is None or self.callback_executor is None:
            return False
        return pr.net_profit_quote >= self.args.min_live_profit_quote

    def _build_direct_submit_tx(self, pr, fq, csv_row: dict) -> Optional[bytes]:
        if self.flashbots is None or self.callback_executor is None:
            return None
        try:
            gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
            self.callback_executor._validate_gas_cap(gas_params)
            self.callback_executor._validate_firm_quote_freshness(fq)
            tx = self.callback_executor.build_tx(pr, fq, gas_params=gas_params)
            raw_tx = self.flashbots.sign_transaction(tx)
            csv_row["tx_hash"] = Web3.keccak(raw_tx).hex()
            reason = (
                "skip bundle simulation after eth_call"
                if self.args.skip_bundle_sim_after_eth_call
                else "direct submit fast path"
            )
            csv_row["flashbots_ok"] = "skipped"
            csv_row["flashbots_error"] = reason
            csv_row["flashbots_resimulated"] = False
            csv_row["simulated_gas_cost_quote"] = pr.gas_cost_quote
            csv_row["simulated_net_profit_quote"] = pr.net_profit_quote
            csv_row["simulated_required_token_profit_quote"] = (
                self._required_token_profit_quote(pr)
            )
            csv_row["simulated_profit_passed"] = True
            csv_row["submit_status"] = "candidate: direct submit"
            logger.warning(
                f"[DIRECT SUBMIT] net={pr.net_profit_quote:.4f} quote "
                f"threshold={self.args.direct_submit_min_net_quote:.2f} "
                f"minLive={self.args.min_live_profit_quote:.2f}; {reason}"
            )
            return raw_tx
        except Exception as e:
            logger.warning(f"[DIRECT SUBMIT ERROR] {e}")
            csv_row["submit_status"] = "blocked: direct submit build error"
            csv_row["flashbots_error"] = str(e)
            return None

    def _eth_call_and_reprice(
        self,
        pair: PairContext,
        opp,
        pr,
        fq,
        gas_gwei: float,
        eth_usdt: float,
        csv_row: dict,
    ):
        current = pr
        iterations = max(1, int(self.args.gas_refine_iterations))
        for i in range(iterations):
            sim = _eth_call_simulate(self.w3, self.wallet, self.contract_addr, current, fq)
            gas_estimate = self._int_or_none(sim.get("gas_estimate"))

            if i == 0:
                csv_row["probe_eth_call_gas_estimate"] = gas_estimate or ""
                csv_row["probe_eth_call_elapsed_ms"] = round(sim["elapsed_ms"], 2)
                csv_row["probe_gas_cost_quote"] = current.gas_cost_quote
                csv_row["probe_net_profit_quote"] = current.net_profit_quote

            csv_row["eth_call_ok"] = True
            csv_row["eth_call_error"] = ""
            csv_row["eth_call_gas_estimate"] = gas_estimate or ""
            csv_row["eth_call_elapsed_ms"] = round(sim["elapsed_ms"], 2)
            logger.info(
                f"[ETH_CALL OK] iter={i + 1} gas_estimate={gas_estimate} "
                f"elapsed={sim['elapsed_ms']:.0f}ms calldataBytes={sim['calldata_bytes']}"
            )

            if gas_estimate is None:
                return current
            if gas_estimate > CALLBACK_GAS_LIMIT:
                csv_row["eth_call_gas_over_limit"] = True
                logger.warning(
                    f"[GAS_REFINE] estimateGas={gas_estimate} exceeds "
                    f"tx gas limit={CALLBACK_GAS_LIMIT}"
                )

            refined = pair.calculator.calculate_profit_exact(
                opp.direction,
                opp.pool_name,
                fq,
                gas_gwei,
                eth_usdt,
                gas_units=gas_estimate,
            )
            refined = self._with_token_profit_guard(pair, refined, csv_row, prefix="refined")
            self._update_csv_profit_fields(csv_row, refined, prefix="refined")
            logger.info(
                f"[GAS_REFINE] iter={i + 1} estimateGas={gas_estimate} "
                f"gross={refined.gross_profit_quote:.4f} quote "
                f"gas={refined.gas_cost_quote:.4f} "
                f"bribe={refined.coinbase_bribe_quote:.4f} "
                f"net={refined.net_profit_quote:.4f}"
            )

            stable_payload = (
                current.min_profit_raw == refined.min_profit_raw
                and current.coinbase_bribe_wei == refined.coinbase_bribe_wei
            )
            current = refined
            if stable_payload and i > 0:
                break

        return current

    async def _flashbots_simulate(
        self,
        pair: PairContext,
        opp,
        pr,
        fq,
        csv_row: dict,
        gas_gwei: float,
        eth_usdt: float,
        target_block: int,
    ) -> Optional[bytes]:
        if self.flashbots is None or self.callback_executor is None:
            logger.warning("[FLASHBOTS SIM ERROR] Flashbots client not initialized")
            self.stats.flashbots_errors += 1
            csv_row["flashbots_ok"] = False
            csv_row["flashbots_error"] = "Flashbots client not initialized"
            return None

        try:
            if pr.net_profit_quote < self.args.min_sim_profit_quote:
                logger.info(
                    f"[LIVE GUARD] net={pr.net_profit_quote:.2f} quote below "
                    f"minSim=${self.args.min_sim_profit_quote:.2f}; skip Flashbots"
                )
                csv_row["flashbots_ok"] = False
                csv_row["flashbots_error"] = "below min sim profit"
                return None

            gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
            self.callback_executor._validate_gas_cap(gas_params)
            self.callback_executor._validate_firm_quote_freshness(fq)
            tx = self.callback_executor.build_tx(pr, fq, gas_params=gas_params)
            raw_tx = self.flashbots.sign_transaction(tx)
            csv_row["tx_hash"] = Web3.keccak(raw_tx).hex()
            csv_row["flashbots_sim_target_block"] = target_block
            csv_row["flashbots_sim_state_block"] = target_block - 1
            started = time.time()
            result = await self.flashbots.simulate_bundle_async([raw_tx], target_block)
            elapsed_ms = (time.time() - started) * 1000
            csv_row["flashbots_probe_elapsed_ms"] = round(elapsed_ms, 2)
            total_gas_used = self._int_or_none(result.get("totalGasUsed"))
            csv_row["flashbots_probe_total_gas_used"] = total_gas_used or ""
            csv_row["flashbots_resimulated"] = False
            self._update_flashbots_result_fields(csv_row, result, eth_usdt)

            if total_gas_used is not None:
                final_pr = pair.calculator.calculate_profit_exact(
                    opp.direction,
                    opp.pool_name,
                    fq,
                    gas_gwei,
                    eth_usdt,
                    gas_units=total_gas_used,
                )
                final_required_quote = (
                    float(final_pr.gas_cost_quote)
                    + float(pr.coinbase_bribe_quote)
                    + float(self.args.min_live_profit_quote)
                )
                final_required_raw = int(final_required_quote * 10 ** pair.quote_decimals)
                submitted_net = (
                    float(final_pr.gross_profit_quote)
                    - float(final_pr.gas_cost_quote)
                    - float(pr.coinbase_bribe_quote)
                )
                csv_row["sim_single_required_token_profit_quote"] = final_required_quote
                csv_row["sim_single_net_profit_quote"] = submitted_net
                if (
                    pr.net_profit_quote >= self.args.single_sim_min_net_quote
                    and submitted_net >= self.args.min_live_profit_quote
                    and final_required_raw <= pr.min_profit_raw
                ):
                    self.stats.flashbots_ok += 1
                    csv_row["flashbots_ok"] = True
                    csv_row["flashbots_error"] = ""
                    csv_row["flashbots_elapsed_ms"] = round(elapsed_ms, 2)
                    csv_row["flashbots_total_gas_used"] = total_gas_used
                    csv_row["simulated_gas_cost_quote"] = final_pr.gas_cost_quote
                    csv_row["simulated_net_profit_quote"] = submitted_net
                    csv_row["simulated_required_token_profit_quote"] = final_required_quote
                    csv_row["simulated_profit_passed"] = True
                    logger.info(
                        f"[FLASHBOTS SIM OK] elapsed={elapsed_ms:.0f}ms "
                        f"simTargetBlock={target_block} "
                        f"gasUsed={total_gas_used} simulatedNet=${submitted_net:.4f} "
                        "resim=False"
                    )
                    logger.debug(f"[FLASHBOTS SIM RESULT] {result}")
                    return raw_tx

            if total_gas_used is not None:
                pr = pair.calculator.calculate_profit_exact(
                    opp.direction,
                    opp.pool_name,
                    fq,
                    gas_gwei,
                    eth_usdt,
                    gas_units=total_gas_used,
                )
                pr = self._with_token_profit_guard(pair, pr, csv_row, prefix="sim_refined")
                self._update_csv_profit_fields(csv_row, pr, prefix="sim_refined")
                tx = self.callback_executor.build_tx(pr, fq, gas_params=gas_params)
                raw_tx = self.flashbots.sign_transaction(tx)
                csv_row["tx_hash"] = Web3.keccak(raw_tx).hex()
                started = time.time()
                result = await self.flashbots.simulate_bundle_async([raw_tx], target_block)
                elapsed_ms = (time.time() - started) * 1000
                csv_row["flashbots_resimulated"] = True
                self._update_flashbots_result_fields(csv_row, result, eth_usdt)

            self.stats.flashbots_ok += 1
            csv_row["flashbots_ok"] = True
            csv_row["flashbots_error"] = ""
            csv_row["flashbots_elapsed_ms"] = round(elapsed_ms, 2)
            total_gas_used = self._int_or_none(result.get("totalGasUsed"))
            csv_row["flashbots_total_gas_used"] = total_gas_used or ""
            simulated_net = pr.net_profit_quote
            final_pr = pr
            if total_gas_used is not None:
                final_pr = pair.calculator.calculate_profit_exact(
                    opp.direction,
                    opp.pool_name,
                    fq,
                    gas_gwei,
                    eth_usdt,
                    gas_units=total_gas_used,
                )
                final_pr = self._with_token_profit_guard(pair, final_pr, csv_row, prefix="sim_final")
                simulated_gas_cost = final_pr.gas_cost_quote
                simulated_net = final_pr.net_profit_quote
                csv_row["simulated_gas_cost_quote"] = simulated_gas_cost
                csv_row["simulated_net_profit_quote"] = simulated_net
                csv_row["simulated_required_token_profit_quote"] = (
                    self._required_token_profit_quote(final_pr)
                )
                csv_row["simulated_profit_passed"] = (
                    simulated_net >= self.args.min_live_profit_quote
                )
            logger.info(
                f"[FLASHBOTS SIM OK] elapsed={elapsed_ms:.0f}ms "
                f"simTargetBlock={target_block} "
                f"gasUsed={total_gas_used} simulatedNet=${simulated_net:.4f} "
                f"resim={csv_row.get('flashbots_resimulated')}"
            )
            logger.debug(f"[FLASHBOTS SIM RESULT] {result}")
            if simulated_net < self.args.min_live_profit_quote:
                logger.info(
                    f"[LIVE GUARD] simulatedNet=${simulated_net:.2f} below "
                    f"minLive=${self.args.min_live_profit_quote:.2f}; skip submit"
                )
                csv_row["submit_status"] = "blocked: below simulated profit"
                return None
            if final_pr.min_profit_raw != pr.min_profit_raw or final_pr.coinbase_bribe_wei != pr.coinbase_bribe_wei:
                logger.info(
                    "[LIVE GUARD] final simulated gas changes bribe/minProfit payload; "
                    "skip submit instead of sending an unsimulated final tx"
                )
                csv_row["submit_status"] = "blocked: unstable simulated gas"
                return None
            return raw_tx
        except Exception as e:
            self.stats.flashbots_errors += 1
            csv_row["flashbots_ok"] = False
            csv_row["flashbots_error"] = str(e)
            logger.warning(f"[FLASHBOTS SIM ERROR] {e}")
            return None

    def _submit_best_for_each_target(self, candidates: list[PendingSubmit]) -> None:
        by_target: dict[int, list[PendingSubmit]] = {}
        for candidate in candidates:
            by_target.setdefault(candidate.target_block, []).append(candidate)

        for target_block, target_candidates in by_target.items():
            by_quote: dict[str, list[PendingSubmit]] = {}
            for candidate in target_candidates:
                quote_symbol = str(
                    candidate.csv_row.get("quote_symbol")
                    or candidate.csv_row.get("pair")
                    or "UNKNOWN"
                )
                by_quote.setdefault(quote_symbol, []).append(candidate)

            selected: list[PendingSubmit] = []
            for quote_symbol, quote_candidates in by_quote.items():
                best = max(quote_candidates, key=lambda c: c.guard_net)
                selected.append(best)
                for candidate in quote_candidates:
                    if candidate is best:
                        continue
                    candidate.csv_row["submit_status"] = (
                        f"blocked: lower simulated net for target {target_block} "
                        f"quote {quote_symbol}; best={best.guard_net:.4f}"
                    )
                    logger.info(
                        f"[SUBMIT SKIP] target={target_block} quote={quote_symbol} "
                        f"lower candidate pair={candidate.csv_row.get('pair')} "
                        f"pool={candidate.csv_row.get('pool')} "
                        f"net={candidate.guard_net:.2f} quote "
                        f"best={best.guard_net:.2f} quote"
                    )

            if len(selected) > 1:
                logger.warning(
                    f"[SUBMIT SELECT] target={target_block} submitting "
                    f"{len(selected)} quote-group best candidates in parallel: "
                    + " | ".join(
                        f"{c.csv_row.get('quote_symbol') or c.csv_row.get('pair')} "
                        f"{c.csv_row.get('pool')} net={c.guard_net:.2f}"
                        for c in selected
                    )
                )
            elif len(target_candidates) > 1:
                only = selected[0]
                logger.warning(
                    f"[SUBMIT SELECT] target={target_block} choosing best of "
                    f"{len(target_candidates)} candidates for quote group: "
                    f"pair={only.csv_row.get('pair')} pool={only.csv_row.get('pool')} "
                    f"net={only.guard_net:.2f} quote"
                )

            for candidate in selected:
                self._submit(candidate.raw_tx, candidate.pr, candidate.csv_row, target_block=target_block)

    def _submit(self, raw_tx: bytes, pr, csv_row: dict, target_block: int) -> None:
        if self.flashbots is None:
            logger.warning("[SUBMIT ERROR] Flashbots client not initialized")
            csv_row["submit_status"] = "error: no flashbots client"
            return
        if self._local_rpc:
            logger.warning("[SUBMIT BLOCKED] local/fork RPC")
            csv_row["submit_status"] = "blocked: local rpc"
            return
        guard_net = self._float_or_default(
            csv_row.get("simulated_net_profit_quote"),
            pr.net_profit_quote,
        )
        if guard_net < self.args.min_live_profit_quote:
            logger.warning(
                f"[SUBMIT BLOCKED] net=${guard_net:.2f} below "
                f"minLive=${self.args.min_live_profit_quote:.2f}"
            )
            csv_row["submit_status"] = "blocked: below min profit"
            return

        self.stats.submissions += 1
        max_target_block = target_block
        current_block = self.flashbots.get_current_block()
        if current_block >= target_block:
            logger.warning(
                f"[SUBMIT STALE] observedBlock={csv_row.get('block')} "
                f"currentBlock={current_block} target={target_block}; "
                "skip stale bundle"
            )
            csv_row["submit_status"] = "blocked: stale target"
            return

        current_block = self.flashbots.get_current_block()
        csv_row["submit_current_block"] = current_block
        csv_row["submit_target_block"] = target_block
        ms_until_target = self._estimate_ms_until_target(
            csv_row.get("block"),
            target_block,
        )
        csv_row["submit_ms_until_target_est"] = round(ms_until_target, 0)
        if current_block >= target_block:
            logger.warning(
                f"[SUBMIT STALE] observedBlock={csv_row.get('block')} "
                f"currentBlock={current_block} target={target_block}; "
                "skip stale bundle"
            )
            csv_row["submit_status"] = "blocked: stale target"
            return
        logger.warning(
            f"[SUBMIT ENABLED] scheduling one-block bundle observedBlock={csv_row.get('block')} "
            f"currentBlock={current_block} target={target_block}; "
            f"msUntilTarget≈{ms_until_target:.0f} net={guard_net:.2f} quote"
        )
        csv_row["submit_status"] = f"scheduled: target {target_block}"
        csv_row["bundle_hash"] = self._bundle_hash([raw_tx])
        asyncio.create_task(
            self._submit_and_wait_background(
                [raw_tx],
                target_block,
                csv_row,
                max_target_block=max_target_block,
            )
        )

    async def _submit_and_wait_background(
        self,
        signed_txs: list[bytes],
        target_block: int,
        csv_row: dict,
        max_target_block: int,
    ) -> None:
        if self.flashbots is None:
            return
        current_target = target_block
        while current_target <= max_target_block:
            current_block = self.flashbots.get_current_block()
            if current_block >= current_target:
                logger.warning(
                    f"[SUBMIT STALE] currentBlock={current_block} "
                    f"target={current_target}; no retry"
                )
                break
            csv_row["last_submit_target_block"] = current_target
            diagnostic_path = self._write_bundle_diagnostic(
                signed_txs,
                current_target,
                csv_row,
                status="submitted",
            )
            if diagnostic_path:
                csv_row["bundle_diagnostic_path"] = diagnostic_path
            included = await self.flashbots.send_bundle_once_and_wait(
                signed_txs,
                current_target,
            )
            if included:
                self.stats.inclusions += 1
                csv_row["submit_status"] = f"included: target {current_target}"
                logger.info(f"[SUBMIT INCLUDED] target={current_target}")
                if diagnostic_path:
                    asyncio.create_task(
                        self._diagnose_bundle_target(
                            signed_txs,
                            current_target,
                            diagnostic_path,
                            outcome="included",
                        )
                    )
                return
            if diagnostic_path:
                asyncio.create_task(
                    self._diagnose_bundle_target(
                        signed_txs,
                        current_target,
                        diagnostic_path,
                        outcome="missed",
                    )
                )
            break
        self.stats.misses += 1
        csv_row["submit_status"] = f"missed: target {target_block}"
        logger.warning("[SUBMIT MISSED]")

    def _write_bundle_diagnostic(
        self,
        signed_txs: list[bytes],
        target_block: int,
        csv_row: dict,
        status: str,
    ) -> str:
        if not self.args.bundle_diagnostics_dir:
            return ""
        bundle_hash = self._bundle_hash(signed_txs)
        tx_hashes = [Web3.keccak(tx).hex() for tx in signed_txs]
        stamp = datetime.now().strftime("%Y%m%d")
        directory = os.path.join(self.args.bundle_diagnostics_dir, stamp)
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"{target_block}_{bundle_hash[:12]}.json")
        metadata_keys = [
            "ts",
            "block",
            "pair",
            "quote_symbol",
            "direction",
            "pool",
            "pool_address",
            "size_weth",
            "refined_gross_profit_quote",
            "refined_gas_cost_quote",
            "refined_coinbase_bribe_quote",
            "refined_net_profit_quote",
            "refined_required_token_profit_quote",
            "eth_call_gas_estimate",
            "submit_ms_until_target_est",
            "submit_current_block",
            "submit_target_block",
            "last_submit_target_block",
            "min_live_profit_quote",
            "direct_submit_min_net_quote",
            "skip_bundle_sim_after_eth_call",
        ]
        payload = {
            "created_at": datetime.now().isoformat(timespec="milliseconds"),
            "status": status,
            "target_block": target_block,
            "bundle_hash": bundle_hash,
            "tx_hashes": tx_hashes,
            "raw_txs": [self._raw_tx_hex(tx) for tx in signed_txs],
            "metadata": {key: csv_row.get(key, "") for key in metadata_keys},
            "diagnostics": {},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True, default=str)
        logger.info(
            f"[BUNDLE DIAG] saved raw bundle target={target_block} "
            f"bundleHash={bundle_hash} path={path}"
        )
        return path

    async def _diagnose_bundle_target(
        self,
        signed_txs: list[bytes],
        target_block: int,
        diagnostic_path: str,
        outcome: str,
    ) -> None:
        if self.flashbots is None:
            return
        bundle_hash = self._bundle_hash(signed_txs)
        diagnostics: dict = {
            "outcome": outcome,
            "checked_at": datetime.now().isoformat(timespec="milliseconds"),
        }
        try:
            started = time.time()
            result = await self.flashbots.call_bundle_diagnostic_async(
                signed_txs,
                target_block,
                target_block - 1,
            )
            diagnostics["eth_callBundle"] = {
                "ok": True,
                "elapsed_ms": round((time.time() - started) * 1000, 2),
                "result": self._json_safe(result),
            }
            logger.info(
                f"[BUNDLE DIAG] eth_callBundle OK target={target_block} "
                f"bundleHash={bundle_hash}"
            )
        except Exception as e:
            diagnostics["eth_callBundle"] = {
                "ok": False,
                "error": str(e),
            }
            logger.warning(
                f"[BUNDLE DIAG] eth_callBundle error target={target_block} "
                f"bundleHash={bundle_hash}: {e}"
            )

        try:
            started = time.time()
            stats = await self.flashbots.get_bundle_stats_v2_async(
                bundle_hash,
                target_block,
            )
            diagnostics["flashbots_getBundleStatsV2"] = {
                "ok": True,
                "elapsed_ms": round((time.time() - started) * 1000, 2),
                "result": self._json_safe(stats),
            }
            logger.info(
                f"[BUNDLE DIAG] getBundleStatsV2 OK target={target_block} "
                f"bundleHash={bundle_hash}: {stats}"
            )
        except Exception as e:
            diagnostics["flashbots_getBundleStatsV2"] = {
                "ok": False,
                "error": str(e),
            }
            logger.warning(
                f"[BUNDLE DIAG] getBundleStatsV2 error target={target_block} "
                f"bundleHash={bundle_hash}: {e}"
            )

        self._merge_bundle_diagnostic(diagnostic_path, diagnostics)

    def _merge_bundle_diagnostic(self, path: str, diagnostics: dict) -> None:
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError):
            payload = {}
        payload.setdefault("diagnostics", {}).update(diagnostics)
        payload["updated_at"] = datetime.now().isoformat(timespec="milliseconds")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True, default=str)

    @staticmethod
    def _bundle_hash(signed_txs: list[bytes]) -> str:
        tx_hashes = b"".join(Web3.keccak(tx) for tx in signed_txs)
        return Web3.keccak(tx_hashes).hex()

    @staticmethod
    def _raw_tx_hex(tx: bytes) -> str:
        value = tx.hex()
        return value if value.startswith("0x") else f"0x{value}"

    @classmethod
    def _json_safe(cls, value):
        if isinstance(value, bytes):
            return cls._raw_tx_hex(value)
        if hasattr(value, "hex") and callable(value.hex):
            try:
                return value.hex()
            except Exception:
                pass
        if isinstance(value, dict):
            return {str(k): cls._json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls._json_safe(v) for v in value]
        return value

    def _base_csv_row(self, block_number: int, pair: PairContext, opp, pr, fq, calldata_bytes: int) -> dict:
        now = time.time()
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "block": block_number,
            "pair": pair.name,
            "quote_symbol": pair.quote_symbol,
            "quote_address": pair.quote_address,
            "mode": self.args.mode,
            "simulate": self.args.simulate,
            "submit_enabled": self.args.submit,
            "contract": Web3.to_checksum_address(self.contract_addr),
            "direction": pr.direction,
            "pool": pr.pool_name,
            "pool_address": pr.pool_address,
            "size_weth": pr.size_weth,
            "screen_est_profit_quote": opp.estimated_profit_quote,
            "screen_spread_bps": opp.spread_bps,
            "screen_gas_limit": self.args.screen_gas_limit,
            "screen_min_profit_quote": self.args.screen_min_profit_quote,
            "firm_router": fq.router,
            "firm_token_in": _token_sym(fq.token_in),
            "firm_amount_in": fq.amount_in_human,
            "firm_token_out": _token_sym(fq.token_out),
            "firm_amount_out": fq.amount_out_human,
            "firm_expiry": fq.expiry,
            "firm_ttl_seconds": fq.expiry - int(now) if fq.expiry else "",
            "gross_profit_quote": pr.gross_profit_quote,
            "gas_cost_quote": pr.gas_cost_quote,
            "coinbase_bribe_quote": pr.coinbase_bribe_quote,
            "coinbase_bribe_wei": pr.coinbase_bribe_wei,
            "net_profit_quote": pr.net_profit_quote,
            "min_profit_raw": pr.min_profit_raw,
            "min_live_profit_quote": self.args.min_live_profit_quote,
            "min_sim_profit_quote": self.args.min_sim_profit_quote,
            "zero_for_one": pr.zero_for_one,
            "amount_specified_raw": pr.amount_specified_raw,
            "calldata_bytes": calldata_bytes,
            "probe_gas_cost_quote": "",
            "probe_net_profit_quote": "",
            "probe_eth_call_gas_estimate": "",
            "probe_eth_call_elapsed_ms": "",
            "refined_gross_profit_quote": "",
            "refined_gas_cost_quote": "",
            "refined_coinbase_bribe_quote": "",
            "refined_coinbase_bribe_wei": "",
            "refined_net_profit_quote": "",
            "refined_min_profit_raw": "",
            "refined_required_token_profit_quote": "",
            "refined_amount_specified_raw": "",
            "eth_call_ok": "",
            "eth_call_error": "",
            "eth_call_gas_estimate": "",
            "eth_call_gas_over_limit": "",
            "eth_call_elapsed_ms": "",
            "flashbots_ok": "",
            "flashbots_error": "",
            "direct_submit_min_net_quote": self.args.direct_submit_min_net_quote,
            "skip_bundle_sim_after_eth_call": self.args.skip_bundle_sim_after_eth_call,
            "flashbots_sim_target_block": "",
            "flashbots_sim_state_block": "",
            "flashbots_sim_relay": "",
            "flashbots_bundle_hash": "",
            "flashbots_coinbase_diff_wei": "",
            "flashbots_coinbase_diff_quote": "",
            "flashbots_tx_coinbase_diff_wei": "",
            "flashbots_tx_eth_sent_to_coinbase_wei": "",
            "flashbots_tx_gas_fees_wei": "",
            "flashbots_tx_effective_priority_fee_wei": "",
            "flashbots_probe_elapsed_ms": "",
            "flashbots_probe_total_gas_used": "",
            "flashbots_resimulated": "",
            "flashbots_elapsed_ms": "",
            "flashbots_total_gas_used": "",
            "sim_single_required_token_profit_quote": "",
            "sim_single_net_profit_quote": "",
            "sim_refined_required_token_profit_quote": "",
            "sim_final_required_token_profit_quote": "",
            "simulated_gas_cost_quote": "",
            "simulated_net_profit_quote": "",
            "simulated_required_token_profit_quote": "",
            "simulated_profit_passed": "",
            "tx_hash": "",
            "bundle_hash": "",
            "bundle_diagnostic_path": "",
            "submit_current_block": "",
            "submit_target_block": "",
            "submit_ms_until_target_est": "",
            "last_submit_target_block": "",
            "submit_status": "not_submitted",
            "cycle_error": "",
        }

    @staticmethod
    def _update_csv_profit_fields(row: dict, pr, prefix: Optional[str] = None) -> None:
        fields = {
            "gas_cost_quote": pr.gas_cost_quote,
            "coinbase_bribe_quote": pr.coinbase_bribe_quote,
            "coinbase_bribe_wei": pr.coinbase_bribe_wei,
            "net_profit_quote": pr.net_profit_quote,
            "gross_profit_quote": pr.gross_profit_quote,
            "min_profit_raw": pr.min_profit_raw,
            "amount_specified_raw": pr.amount_specified_raw,
        }
        for key, value in fields.items():
            row[f"{prefix}_{key}" if prefix else key] = value

    def _required_token_profit_quote(self, pr) -> float:
        return max(
            0.0,
            float(pr.gas_cost_quote)
            + float(pr.coinbase_bribe_quote)
            + float(self.args.min_live_profit_quote),
        )

    def _with_token_profit_guard(
        self,
        pair: PairContext,
        pr,
        row: Optional[dict] = None,
        prefix: Optional[str] = None,
    ):
        required_quote = self._required_token_profit_quote(pr)
        guarded = replace(
            pr,
            min_profit_raw=int(required_quote * 10 ** pair.quote_decimals),
        )
        if row is not None:
            key = "required_token_profit_quote"
            row[f"{prefix}_{key}" if prefix else key] = required_quote
        return guarded

    def _estimate_ms_until_target(self, observed_block, target_block: int) -> float:
        try:
            observed = int(observed_block)
        except (TypeError, ValueError):
            return 0.0
        seen_at = self._block_seen_times.get(observed)
        if seen_at is None:
            return 0.0
        expected_target_time = seen_at + (target_block - observed) * self.args.block_seconds
        return max(0.0, (expected_target_time - time.time()) * 1000)

    @staticmethod
    def _update_flashbots_result_fields(row: dict, result: dict, eth_price_quote: float) -> None:
        row["flashbots_sim_relay"] = result.get("_relay", "")
        row["flashbots_bundle_hash"] = result.get("bundleHash", "")
        coinbase_diff = CallbackMonitor._int_or_none(result.get("coinbaseDiff"))
        if coinbase_diff is not None:
            row["flashbots_coinbase_diff_wei"] = coinbase_diff
            row["flashbots_coinbase_diff_quote"] = (
                coinbase_diff / 10 ** WETH_DECIMALS * eth_price_quote
            )

        results = result.get("results") or []
        if not results:
            return
        tx_result = results[0] or {}
        tx_coinbase_diff = CallbackMonitor._int_or_none(tx_result.get("coinbaseDiff"))
        eth_sent = CallbackMonitor._int_or_none(tx_result.get("ethSentToCoinbase"))
        gas_fees = CallbackMonitor._int_or_none(tx_result.get("gasFees"))
        gas_used = CallbackMonitor._int_or_none(tx_result.get("gasUsed"))
        if tx_coinbase_diff is not None:
            row["flashbots_tx_coinbase_diff_wei"] = tx_coinbase_diff
        if eth_sent is not None:
            row["flashbots_tx_eth_sent_to_coinbase_wei"] = eth_sent
        if gas_fees is not None:
            row["flashbots_tx_gas_fees_wei"] = gas_fees
        if (
            tx_coinbase_diff is not None
            and gas_fees is not None
            and gas_used
            and gas_used > 0
        ):
            row["flashbots_tx_effective_priority_fee_wei"] = (
                (tx_coinbase_diff - gas_fees) // gas_used
            )

    @staticmethod
    def _int_or_none(value) -> Optional[int]:
        if value is None or value == "":
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            return int(value, 0)
        return int(value)

    @staticmethod
    def _float_or_default(value, default: float) -> float:
        try:
            if value is None or value == "":
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    def _write_csv_row(self, row: dict) -> None:
        if not self.args.csv_path:
            return
        self._append_csv_row(self.args.csv_path, row)

    def _record_best_candidate(
        self,
        pair: PairContext,
        block_number: int,
        gas_cost_quote: float,
        opportunity_passed: bool,
    ) -> None:
        candidate = pair.detector.last_best_candidate
        if candidate is None:
            logger.info(f"[BEST_CANDIDATE] pair={pair.name} none")
            row = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "block": block_number,
                "pair": pair.name,
                "quote_symbol": pair.quote_symbol,
                "candidate_found": False,
                "opportunity_passed": opportunity_passed,
                "direction": "",
                "pool": "",
                "pool_address": "",
                "size_weth": "",
                "estimated_profit_quote": "",
                "spread_bps": "",
                "native_vwap": "",
                "uni_vwap": "",
                "gas_cost_quote": gas_cost_quote,
                "screen_gas_limit": self.args.screen_gas_limit,
                "min_profit_quote": self.args.screen_min_profit_quote,
                "min_screen_spread_bps": MIN_SCREEN_SPREAD_BPS,
            }
        else:
            logger.info(
                f"[BEST_CANDIDATE] pair={pair.name} dir={candidate.direction} "
                f"pool={candidate.pool_name} size={candidate.size_weth:.4f}W "
                f"estNet={candidate.estimated_profit_quote:.2f} {pair.quote_symbol} "
                f"spread={candidate.spread_bps:.1f}bps native={candidate.native_vwap:.2f} "
                f"uni={candidate.uni_vwap:.2f} pass={opportunity_passed}"
            )
            row = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "block": block_number,
                "pair": pair.name,
                "quote_symbol": pair.quote_symbol,
                "candidate_found": True,
                "opportunity_passed": opportunity_passed,
                "direction": candidate.direction,
                "pool": candidate.pool_name,
                "pool_address": candidate.pool_address,
                "size_weth": candidate.size_weth,
                "estimated_profit_quote": candidate.estimated_profit_quote,
                "spread_bps": candidate.spread_bps,
                "native_vwap": candidate.native_vwap,
                "uni_vwap": candidate.uni_vwap,
                "gas_cost_quote": gas_cost_quote,
                "screen_gas_limit": self.args.screen_gas_limit,
                "min_profit_quote": self.args.screen_min_profit_quote,
                "min_screen_spread_bps": MIN_SCREEN_SPREAD_BPS,
            }

        if self.args.diagnostic_csv_path:
            self._append_csv_row(self.args.diagnostic_csv_path, row)

    @staticmethod
    def _append_csv_row(path: str, row: dict) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        exists = os.path.exists(path)
        fieldnames = list(row.keys())
        if exists:
            try:
                with open(path, newline="", encoding="utf-8") as existing:
                    reader = csv.reader(existing)
                    header = next(reader, None)
                    if header:
                        fieldnames = header
            except OSError:
                pass
        safe_row = {key: row.get(key, "") for key in fieldnames}
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            if not exists:
                writer.writeheader()
            writer.writerow(safe_row)

    @staticmethod
    def _is_local_rpc(url: str) -> bool:
        host = urlparse(url).hostname or ""
        return host in {"127.0.0.1", "localhost", "::1"}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Continuous callback arbitrage monitor")
    parser.add_argument(
        "--contract",
        default="",
        help="NativeUniCallbackArb address. Defaults to CALLBACK_ARBITRAGE_CONTRACT_ADDRESS.",
    )
    parser.add_argument(
        "--simulate",
        choices=["eth-call", "flashbots", "both", "none", "off"],
        default="eth-call",
        help="Simulation mode. flashbots/both run eth_call first, then Flashbots simulate.",
    )
    parser.add_argument(
        "--mode",
        choices=["block", "fixed"],
        default="block",
        help="block waits for new blocks and samples near next block -4s; fixed uses a plain interval.",
    )
    parser.add_argument("--pre-block-seconds", type=float, default=4.0)
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--block-poll-seconds", type=float, default=0.5)
    parser.add_argument("--interval-seconds", type=float, default=3.0)
    parser.add_argument(
        "--full-refresh-seconds",
        type=float,
        default=120.0,
        help="Background full tick/liquidity refresh interval. 0 disables background full refresh.",
    )
    parser.add_argument(
        "--full-refresh-offset-seconds",
        type=float,
        default=2.0,
        help="After a new block, wait this long before starting background full refresh.",
    )
    parser.add_argument("--max-cycles", type=int, default=0, help="0 means run forever.")
    parser.add_argument("--stats-every", type=int, default=10)
    parser.add_argument("--priority-fee-gwei", type=float, default=3.0)
    parser.add_argument(
        "--screen-gas-limit",
        type=int,
        default=int(os.environ.get("CALLBACK_SCREEN_GAS_LIMIT", "0")),
        help="Gas units used only for opportunity screening/probe profit. Final guard uses simulated gas.",
    )
    parser.add_argument(
        "--screen-min-profit-quote",
        "--screen-min-profit-usdt",
        dest="screen_min_profit_quote",
        type=float,
        default=float(
            os.environ.get(
                "CALLBACK_SCREEN_MIN_PROFIT_QUOTE",
                os.environ.get("CALLBACK_SCREEN_MIN_PROFIT_USDT", "-5"),
            )
        ),
        help="Loose screen threshold before firm quote / eth_call, in the pair quote token.",
    )
    parser.add_argument(
        "--min-sim-profit-quote",
        "--min-sim-profit-usdt",
        dest="min_sim_profit_quote",
        type=float,
        default=float(
            os.environ.get(
                "CALLBACK_MIN_SIM_PROFIT_QUOTE",
                os.environ.get("CALLBACK_MIN_SIM_PROFIT_USDT", "-5"),
            )
        ),
        help="Minimum refined net profit required before Flashbots simulation, in the pair quote token.",
    )
    parser.add_argument(
        "--gas-refine-iterations",
        type=int,
        default=int(os.environ.get("CALLBACK_GAS_REFINE_ITERATIONS", "2")),
        help="eth_call/eth_estimateGas repricing iterations before Flashbots simulation.",
    )
    parser.add_argument(
        "--min-firm-quote-size-weth",
        type=float,
        default=float(os.environ.get("CALLBACK_MIN_FIRM_QUOTE_SIZE_WETH", "0.001")),
        help="Skip Native firm quote for callback candidates smaller than this WETH size.",
    )
    parser.add_argument(
        "--single-sim-min-net-quote",
        type=float,
        default=float(os.environ.get("CALLBACK_SINGLE_SIM_MIN_NET_QUOTE", "0.5")),
        help=(
            "Use one Flashbots simulation, without rebuilding/resimulating, when the "
            "post-estimateGas net profit is at least this quote amount and the first "
            "simulation confirms the existing minProfit/bribe still covers gas."
        ),
    )
    parser.add_argument(
        "--direct-submit-min-net-quote",
        type=float,
        default=float(os.environ.get("CALLBACK_DIRECT_SUBMIT_MIN_NET_QUOTE", "2.0")),
        help=(
            "When live submit is enabled, skip bundle simulation and submit directly "
            "after eth_call succeeds if refined net profit is at least this quote amount. "
            "Set <=0 to disable."
        ),
    )
    parser.add_argument(
        "--skip-bundle-sim-after-eth-call",
        action="store_true",
        default=os.environ.get("CALLBACK_SKIP_BUNDLE_SIM_AFTER_ETH_CALL", "").lower()
        in ("1", "true", "yes", "on"),
        help=(
            "Live callback experiment: after eth_call gas refinement succeeds, "
            "submit directly when refined net profit is at least min-live-profit-quote, "
            "without Flashbots/bloXroute bundle simulation."
        ),
    )
    parser.add_argument(
        "--csv-path",
        default="reports/callback_opportunities.csv",
        help="CSV file for opportunities that reach firm quote evaluation.",
    )
    parser.add_argument(
        "--diagnostic-csv-path",
        default="reports/callback_best_candidates.csv",
        help="CSV file for the best screened candidate from every cycle.",
    )
    parser.add_argument(
        "--bundle-diagnostics-dir",
        default=os.environ.get(
            "CALLBACK_BUNDLE_DIAGNOSTICS_DIR",
            "diagnostics/callback_bundles",
        ),
        help=(
            "Directory for submitted callback bundle post-mortem JSON files. "
            "Set to an empty string to disable raw signed tx capture."
        ),
    )
    parser.add_argument(
        "--min-live-profit-quote",
        "--min-live-profit-usdt",
        dest="min_live_profit_quote",
        type=float,
        default=float(
            os.environ.get(
                "MIN_LIVE_PROFIT_QUOTE",
                os.environ.get("MIN_LIVE_PROFIT_USDT", "1"),
            )
        ),
        help="Minimum net profit required before Flashbots simulate/submit, in the pair quote token.",
    )
    parser.add_argument(
        "--submit",
        action="store_true",
        help="Actually submit Flashbots bundles after eth_call and Flashbots simulate pass.",
    )
    parser.add_argument(
        "--refresh-pools-each-cycle",
        action="store_true",
        help="Slow debug mode: re-scan full Uniswap tick state during every cycle.",
    )
    parser.add_argument(
        "--reuse-pools",
        action="store_true",
        help="Deprecated compatibility flag; hot path now reuses full pool state by default.",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    return args


async def _async_main() -> int:
    args = _parse_args()
    log_path = _setup_logging(args.log_level)
    logger.info(f"log: {log_path}")
    monitor = CallbackMonitor(args)
    return await monitor.run()


def main() -> None:
    try:
        code = asyncio.run(_async_main())
    except KeyboardInterrupt:
        code = 130
    raise SystemExit(code)


if __name__ == "__main__":
    main()
