"""
flashloan_monitor.py - Continuous generic flash-loan arbitrage monitor.

This is the flash-loan counterpart of callback_monitor.py. It watches the same
multi-pair universe from CALLBACK_PAIR_CONFIGS, but evaluates and builds txs
for NativeUniFlashLoanArb instead of the callback executor.

Default behavior is simulation-only. Nothing is submitted unless --submit is
passed.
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
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from eth_account import Account
from web3 import Web3

from callback_dry_run import _token_sym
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
    WETH_DECIMALS,
)
from executor.flashbots_client import FlashbotsClient
from executor.flashloan_trade_executor import (
    FLASHLOAN_ARB_ABI,
    FlashLoanTradeExecutor,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.flashloan_opportunity_detector import FlashLoanOpportunityDetector
from optimizer.flashloan_profit_calculator import (
    FlashLoanProfitCalculator,
    FlashLoanProfitResult,
)

logger = logging.getLogger(__name__)


FLASHLOAN_ERROR_SELECTORS = {
    "0x82b42900": "Unauthorized()",
    "0xed3ba6a6": "Reentrant()",
    "0x48f5c3ed": "InvalidCaller()",
    "0xbfda1f28": "InvalidInitiator()",
    "0x31ce6d0e": "InvalidAsset(address,address)",
    "0x0d2c9524": "InvalidDirection()",
    "0xc1ab6dc1": "InvalidToken()",
    "0x466d7fef": "InvalidRouter()",
    "0x3d2eb44d": "InvalidETHValue(uint256,uint256)",
    "0x203d82d8": "Expired()",
    "0x25ab6564": "NativeCallFailed()",
    "0x71c4efed": "SlippageExceeded(uint256,uint256)",
    "0x4e88422a": "InsufficientProfit(uint256,uint256)",
    "0x090cafda": "InsufficientForRepay(uint256,uint256)",
    "0x83a1b33f": "LegAmountMismatch(uint256,uint256)",
    "0x54a3dcad": "TokenCallFailed(address,bytes)",
    "0xb12d13eb": "ETHTransferFailed()",
    "0x536f6e22": "CoinbaseBribeFailed()",
}


@dataclass
class PairContext:
    name: str
    quote_symbol: str
    quote_address: str
    quote_decimals: int
    native: NativeRFQClient
    uni: UniswapV3Monitor
    detector: FlashLoanOpportunityDetector
    calculator: FlashLoanProfitCalculator


@dataclass
class FlashLoanMonitorStats:
    start_time: float = field(default_factory=time.time)
    cycles: int = 0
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

    def log(self) -> None:
        uptime_min = (time.time() - self.start_time) / 60
        logger.info(
            f"[STATS] uptime={uptime_min:.1f}m cycles={self.cycles} "
            f"opps={self.opportunities} firmQuotes={self.firm_quotes} "
            f"ethCallOk={self.eth_call_ok} ethCallErr={self.eth_call_errors} "
            f"fbOk={self.flashbots_ok} fbErr={self.flashbots_errors} "
            f"submit={self.submissions} included={self.inclusions} "
            f"missed={self.misses} noOpp={self.no_opportunity} "
            f"fullRefresh={self.full_refreshes} fullRefreshErr={self.full_refresh_errors}"
        )


@dataclass
class PendingSubmit:
    raw_tx: bytes
    pr: FlashLoanProfitResult
    row: dict
    target_block: int
    guard_net: float


@dataclass
class CandidateEvaluation:
    row: Optional[dict]
    pending_submit: Optional[PendingSubmit] = None


def _setup_logging(level: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/flashloan_monitor_{stamp}.log"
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

    latest = "logs/flashloan_monitor_latest.log"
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


def _gas_price_gwei(w3: Web3) -> float:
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
    return gas_gwei


def _build_calldata(
    w3: Web3,
    contract_addr: str,
    pr: FlashLoanProfitResult,
    fq,
) -> str:
    contract = w3.eth.contract(
        address=Web3.to_checksum_address(contract_addr),
        abi=FLASHLOAN_ARB_ABI,
    )
    params = FlashLoanTradeExecutor._execution_params(pr, fq)
    return contract.encodeABI(fn_name="executeFlashLoanArb", args=[params])


def _eth_call_simulate(
    w3: Web3,
    from_addr: str,
    contract_addr: str,
    pr: FlashLoanProfitResult,
    fq,
) -> dict:
    calldata = _build_calldata(w3, contract_addr, pr, fq)
    call_tx = {
        "from": Web3.to_checksum_address(from_addr),
        "to": Web3.to_checksum_address(contract_addr),
        "data": calldata,
        "value": fq.value + pr.coinbase_bribe_wei,
    }
    started = time.time()
    result = w3.eth.call(call_tx, "latest")
    elapsed_ms = (time.time() - started) * 1000

    gas_estimate = None
    try:
        gas_estimate = w3.eth.estimate_gas(call_tx)
    except Exception as e:
        logger.warning(f"flash-loan eth_estimateGas failed after eth_call: {e}")

    return {
        "ok": True,
        "return": result.hex(),
        "elapsed_ms": elapsed_ms,
        "gas_estimate": gas_estimate,
        "calldata_bytes": (len(calldata) - 2) // 2,
    }


def _describe_revert(exc: Exception) -> str:
    text = str(exc)
    for selector, name in FLASHLOAN_ERROR_SELECTORS.items():
        if selector in text:
            return f"{name} {text}"
    return text


class FlashLoanMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.wallet = _wallet_address()
        self.contract_addr = args.contract or FLASHLOAN_ARBITRAGE_CONTRACT
        self.taker = (
            Web3.to_checksum_address(self.contract_addr)
            if self.contract_addr and Web3.is_address(self.contract_addr)
            else Web3.to_checksum_address(args.taker or self.wallet)
        )
        self.pairs = self._build_pairs()
        self.stats = FlashLoanMonitorStats()
        self.stop = asyncio.Event()
        self.flashbots: Optional[FlashbotsClient] = None
        self.executor: Optional[FlashLoanTradeExecutor] = None
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None
        self._local_rpc = self._is_local_rpc(ETH_RPC_HTTP)
        self._cycle_context: dict = {}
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
            pairs.append(
                PairContext(
                    name=cfg["name"],
                    quote_symbol=cfg["quote_symbol"],
                    quote_address=cfg["quote_address"],
                    quote_decimals=cfg["quote_decimals"],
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

        logger.info("=" * 72)
        logger.info("FLASHLOAN MONITOR - generic multi-pair")
        logger.info(f"  wallet       : {self.wallet}")
        logger.info(f"  contract     : {self.contract_addr or '<missing>'}")
        logger.info(f"  taker        : {self.taker}")
        logger.info(f"  pairs        : {', '.join(p.name for p in self.pairs)}")
        logger.info(f"  simulate     : {self.args.simulate}")
        logger.info(f"  submit       : {self.args.submit}")
        logger.info(f"  noEval       : {self.args.no_eval}")
        logger.info(f"  mode         : {self.args.mode}")
        logger.info(f"  blockSeconds : {self.args.block_seconds:.2f}")
        logger.info(f"  preBlock     : {self.args.pre_block_seconds:.2f}")
        logger.info(f"  fullRefresh  : {self.args.full_refresh_seconds:.1f}s")
        logger.info(f"  flashGas     : {FLASHLOAN_GAS_LIMIT}")
        logger.info(f"  minFirmSize  : {self.args.min_firm_quote_size_weth:.6f} WETH")
        logger.info(f"  directSubmit : {self.args.direct_submit_min_net_quote:.2f} quote")
        logger.info(f"  csv          : {self.args.csv_path}")
        logger.info("=" * 72)

        if self.args.submit and self._local_rpc:
            logger.error("--submit is not allowed with local/fork RPC.")
            return 2
        if self._needs_contract() and (
            not self.contract_addr or not Web3.is_address(self.contract_addr)
        ):
            logger.error(
                "Missing FLASHLOAN_ARBITRAGE_CONTRACT_ADDRESS. Pass --contract, "
                "or use --simulate none/--no-eval before deployment."
            )
            return 3
        if self._needs_flashbots_client():
            self.flashbots = FlashbotsClient()
            self.executor = FlashLoanTradeExecutor(
                self.flashbots,
                Web3.to_checksum_address(self.contract_addr),
            )

        try:
            await self._full_refresh("startup", blocking=True)
            if self.args.mode == "block":
                await self._block_timed_loop()
            else:
                await self._fixed_loop()
            return 0
        finally:
            if self._full_refresh_task is not None and not self._full_refresh_task.done():
                self._full_refresh_task.cancel()
            for pair in self.pairs:
                await pair.native.close()
            self.stats.log()

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:
                pass

    def _needs_contract(self) -> bool:
        return (
            not self.args.no_eval
            and self.args.simulate not in ("none", "off")
        ) or self.args.submit

    def _needs_flashbots_client(self) -> bool:
        return self.args.submit or self.args.simulate in ("flashbots", "both")

    def _should_eth_call(self) -> bool:
        return self.args.simulate in ("eth-call", "both", "flashbots")

    def _should_flashbots_simulate(self) -> bool:
        return self.args.simulate in ("flashbots", "both") and not self._local_rpc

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
            block_timestamp = int(block["timestamp"])
            if block_number <= last_block:
                await asyncio.sleep(self.args.block_poll_seconds)
                continue

            last_block = block_number
            self._block_seen_times[block_number] = time.time()
            self._schedule_full_refresh_if_due(block_number)
            delay = max(0.0, self.args.block_seconds - self.args.pre_block_seconds)
            target_time = time.time() + delay
            logger.info(
                f"[BLOCK] #{block_number} seen; waiting {delay:.2f}s "
                f"to sample near next block -{self.args.pre_block_seconds:.2f}s"
            )

            while not self.stop.is_set() and time.time() < target_time:
                await asyncio.sleep(min(0.25, target_time - time.time()))
            if self.stop.is_set():
                break

            try:
                latest_number = await asyncio.to_thread(lambda: self.w3.eth.block_number)
            except Exception as e:
                logger.warning(f"[RPC ERROR] block_number failed: {e}; retrying next block")
                continue
            if latest_number != block_number:
                logger.info(
                    f"[SKIP] block advanced to #{latest_number} before target sample time"
                )
                last_block = latest_number - 1
                continue

            seconds_after_block = max(0.0, time.time() - block_timestamp)
            await self._cycle(
                observed_block=block_number,
                current_block=latest_number,
                target_block=block_number + 1,
                seconds_after_block=seconds_after_block,
            )
            if self._max_cycles_reached():
                break

    async def _fixed_loop(self) -> None:
        while not self.stop.is_set():
            try:
                block = await asyncio.to_thread(self.w3.eth.get_block, "latest")
                block_number = int(block["number"])
                block_timestamp = int(block["timestamp"])
                self._block_seen_times.setdefault(block_number, time.time())
            except Exception as e:
                logger.warning(f"[RPC ERROR] get_block latest failed: {e}; retrying")
                await asyncio.sleep(max(1.0, self.args.block_poll_seconds))
                continue
            await self._cycle(
                observed_block=block_number,
                current_block=block_number,
                target_block=block_number + 1,
                seconds_after_block=max(0.0, time.time() - block_timestamp),
            )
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
        await self._full_refresh(f"block_{block_number}", blocking=False)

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

    def _max_cycles_reached(self) -> bool:
        return self.args.max_cycles > 0 and self.stats.cycles >= self.args.max_cycles

    async def _full_refresh(self, reason: str, blocking: bool) -> None:
        started = time.time()
        label = "blocking" if blocking else "background"
        logger.info(f"[FULL_REFRESH] start reason={reason} mode={label}")
        try:
            for pair in self.pairs:
                logger.info(f"[FULL_REFRESH] pair={pair.name}")
                await pair.uni.refresh_full_state(reason=reason)
            self._last_full_refresh = time.time()
            self.stats.full_refreshes += 1
            logger.info(
                f"[FULL_REFRESH] done reason={reason} elapsed={(time.time() - started) * 1000:.0f}ms"
            )
        except Exception as e:
            self.stats.full_refresh_errors += 1
            logger.warning(f"[FULL_REFRESH] failed reason={reason}: {e}", exc_info=True)

    async def _cycle(
        self,
        observed_block: int,
        current_block: int,
        target_block: int,
        seconds_after_block: float,
    ) -> None:
        self.stats.cycles += 1
        t0 = time.time()
        self._cycle_context = {
            "observed_block": observed_block,
            "current_block": current_block,
            "target_block": target_block,
            "seconds_after_block": round(seconds_after_block, 3),
        }
        logger.info(
            f"[CYCLE {self.stats.cycles}] sampling observedBlock={observed_block} "
            f"currentBlock={current_block} targetBlock={target_block} "
            f"secondsAfterBlock={seconds_after_block:.3f}"
        )

        for pair in self.pairs:
            try:
                await pair.native.update_orderbook()
                await pair.uni.refresh_light_state()
            except Exception as e:
                logger.warning(f"[{pair.name}] refresh failed: {e}")

        try:
            gas_gwei = _gas_price_gwei(self.w3)
        except Exception as e:
            logger.warning(f"[GAS] unavailable: {e}")
            return

        candidates = []
        for pair in self.pairs:
            if pair.native.orderbook is None or not pair.uni.is_ready():
                logger.info(f"[{pair.name}] data not ready")
                continue

            eth_quote = pair.uni.get_spot_price()
            gas_cost = FlashLoanProfitCalculator.estimate_gas_cost_quote(
                gas_gwei,
                eth_quote,
                self.args.screen_gas_limit,
            )
            logger.info(
                f"[{pair.name}] "
                + " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.quote_symbol}/WETH"
                    for p in pair.uni.pool_summary()
                )
            )
            logger.info(
                f"[{pair.name}] gas={gas_gwei:.2f}gwei "
                f"eth={eth_quote:.2f} {pair.quote_symbol} "
                f"screenGasCost={gas_cost:.2f} {pair.quote_symbol}"
            )

            opp = pair.detector.detect(gas_cost)
            if opp is None:
                continue
            candidates.append((opp, pair, eth_quote))

        if not candidates:
            self.stats.no_opportunity += 1
            logger.info("No flash-loan opportunity found in this snapshot.")
        else:
            ordered_candidates = sorted(
                candidates,
                key=lambda item: item[0].estimated_profit_quote,
                reverse=True,
            )
            rows_to_write: list[dict] = []
            pending_submits: list[PendingSubmit] = []
            evaluations = await asyncio.gather(
                *[
                    self._evaluate_candidate(pair, opp, gas_gwei, eth_quote)
                    for opp, pair, eth_quote in ordered_candidates
                ],
                return_exceptions=True,
            )
            for result in evaluations:
                if isinstance(result, Exception):
                    logger.warning(f"flash-loan candidate evaluation error: {result}")
                    continue
                if result.row is not None:
                    rows_to_write.append(result.row)
                if result.pending_submit is not None:
                    pending_submits.append(result.pending_submit)

            if pending_submits:
                self._submit_best_for_each_target(pending_submits)

            for row in rows_to_write:
                self._write_csv_row(row)

        elapsed_ms = (time.time() - t0) * 1000
        logger.info(f"[CYCLE {self.stats.cycles}] done in {elapsed_ms:.0f}ms")
        if self.stats.cycles % self.args.stats_every == 0:
            self.stats.log()

    async def _evaluate_candidate(
        self,
        pair: PairContext,
        opp,
        gas_gwei: float,
        eth_quote: float,
    ) -> CandidateEvaluation:
        candidate_started = time.time()
        self.stats.opportunities += 1
        logger.info(
            f"[OPPORTUNITY] pair={pair.name} dir={opp.direction} "
            f"size={opp.size_weth:.4f}W est={opp.estimated_profit_usdt:.2f} "
            f"{pair.quote_symbol} spread={opp.spread_bps:.1f}bps"
        )
        if opp.size_weth < self.args.min_firm_quote_size_weth:
            logger.info(
                f"[FIRM_QUOTE SKIP] pair={pair.name} dir={opp.direction} "
                f"size={opp.size_weth:.8f}W below "
                f"minFirmSize={self.args.min_firm_quote_size_weth:.8f}W"
            )
            row = self._screen_csv_row(pair, opp)
            self._set_candidate_elapsed(row, candidate_started)
            return CandidateEvaluation(row=row)
        if self.args.no_eval:
            row = self._screen_csv_row(pair, opp)
            self._set_candidate_elapsed(row, candidate_started)
            return CandidateEvaluation(row=row)

        eval_result = await pair.calculator.evaluate(
            opp.direction,
            opp.size_weth,
            self.taker,
            gas_gwei,
            eth_quote,
            gas_units=self.args.screen_gas_limit,
            desired_net_profit_quote=self.args.min_live_profit_quote,
        )
        if eval_result is None:
            logger.warning(f"[{pair.name}] firm quote / exact evaluation failed")
            return CandidateEvaluation(row=None)

        self.stats.firm_quotes += 1
        pr, fq = eval_result
        row = self._base_csv_row(pair, opp, pr, fq)
        logger.info(
            f"[FIRM_QUOTE] pair={pair.name} router={fq.router} "
            f"in={fq.amount_in_human:.6f} {_token_sym(fq.token_in)} "
            f"out={fq.amount_out_human:.6f} {_token_sym(fq.token_out)} "
            f"expiry={fq.expiry} value={fq.value}"
        )
        logger.info(
            f"[EXACT] pair={pair.name} dir={pr.direction} "
            f"flash={pr.flash_loan_amount_quote:.4f} {pair.quote_symbol} "
            f"premium={pr.flash_premium_quote:.4f} gross={pr.gross_profit_quote:.4f} "
            f"gas={pr.gas_cost_quote:.4f} bribe={pr.coinbase_bribe_quote:.4f} "
            f"net={pr.net_profit_quote:.4f} profitable={pr.is_profitable}"
        )

        if self.args.simulate in ("none", "off"):
            self._set_candidate_elapsed(row, candidate_started)
            return CandidateEvaluation(row=row)

        current = pr
        if self._should_eth_call():
            try:
                current = await asyncio.to_thread(
                    self._eth_call_and_reprice,
                    pair,
                    opp,
                    pr,
                    fq,
                    gas_gwei,
                    eth_quote,
                    row,
                )
                self.stats.eth_call_ok += 1
            except Exception as e:
                self.stats.eth_call_errors += 1
                row["eth_call_ok"] = False
                row["eth_call_error"] = _describe_revert(e)
                logger.warning(f"[ETH_CALL REVERT/ERROR] pair={pair.name} {row['eth_call_error']}")
                self._set_candidate_elapsed(row, candidate_started)
                return CandidateEvaluation(row=row)

        pending_submit = None
        target_block = self._cycle_context.get("target_block")
        if isinstance(target_block, str) and target_block:
            target_block = int(target_block)
        if not target_block:
            target_block = self.flashbots.get_current_block() + 1 if self.flashbots else 0

        if self.args.submit and self._should_direct_submit(current):
            raw_tx = self._build_direct_submit_tx(current, fq, row)
            if raw_tx is not None:
                guard_net = self._float_or_default(
                    row.get("simulated_net_profit_quote"),
                    current.net_profit_quote,
                )
                row["submit_status"] = (
                    f"candidate: direct pending best-of-block target {target_block}"
                )
                pending_submit = PendingSubmit(
                    raw_tx=raw_tx,
                    pr=current,
                    row=row,
                    target_block=int(target_block),
                    guard_net=guard_net,
                )
        elif self._should_flashbots_simulate():
            sim_result = await self._flashbots_simulate(
                pair,
                opp,
                current,
                fq,
                row,
                gas_gwei,
                eth_quote,
                int(target_block),
            )
            if (
                self.args.submit
                and sim_result is not None
                and pending_submit is None
            ):
                raw_tx, submit_pr = sim_result
                guard_net = self._float_or_default(
                    row.get("simulated_net_profit_quote"),
                    submit_pr.net_profit_quote,
                )
                row["submit_status"] = (
                    f"candidate: pending best-of-block target {target_block}"
                )
                pending_submit = PendingSubmit(
                    raw_tx=raw_tx,
                    pr=submit_pr,
                    row=row,
                    target_block=int(target_block),
                    guard_net=guard_net,
                )

        self._set_candidate_elapsed(row, candidate_started)
        return CandidateEvaluation(row=row, pending_submit=pending_submit)

    def _eth_call_and_reprice(
        self,
        pair: PairContext,
        opp,
        pr: FlashLoanProfitResult,
        fq,
        gas_gwei: float,
        eth_quote: float,
        row: dict,
    ) -> FlashLoanProfitResult:
        if not self.contract_addr or not Web3.is_address(self.contract_addr):
            raise ValueError("missing flash-loan contract for eth_call")

        current = pr
        iterations = max(1, int(self.args.gas_refine_iterations))
        for i in range(iterations):
            sim = _eth_call_simulate(self.w3, self.wallet, self.contract_addr, current, fq)
            gas_estimate = sim.get("gas_estimate")
            if i == 0:
                row["probe_gas_cost_quote"] = current.gas_cost_quote
                row["probe_net_profit_quote"] = current.net_profit_quote
                row["probe_eth_call_gas_estimate"] = gas_estimate or ""
                row["probe_eth_call_elapsed_ms"] = round(sim["elapsed_ms"], 2)
            row["eth_call_ok"] = True
            row["eth_call_error"] = ""
            row["eth_call_elapsed_ms"] = round(sim["elapsed_ms"], 2)
            row["eth_call_gas_estimate"] = gas_estimate or ""
            row["calldata_bytes"] = sim["calldata_bytes"]
            logger.info(
                f"[ETH_CALL OK] pair={pair.name} iter={i + 1} "
                f"gasEstimate={gas_estimate} elapsed={sim['elapsed_ms']:.0f}ms "
                f"calldataBytes={sim['calldata_bytes']}"
            )
            if gas_estimate is None:
                return current
            if gas_estimate > FLASHLOAN_GAS_LIMIT:
                row["eth_call_gas_over_limit"] = True
                logger.warning(
                    f"[GAS_REFINE] pair={pair.name} estimateGas={gas_estimate} "
                    f"exceeds tx gas limit={FLASHLOAN_GAS_LIMIT}"
                )

            refined = pair.calculator.calculate_profit_exact(
                opp.direction,
                fq,
                gas_gwei,
                eth_quote,
                gas_units=gas_estimate,
                desired_net_profit_quote=self.args.min_live_profit_quote,
            )
            self._update_csv_profit_fields(row, refined, prefix="refined")
            logger.info(
                f"[GAS_REFINE] pair={pair.name} iter={i + 1} gas={gas_estimate} "
                f"net={refined.net_profit_quote:.4f} {pair.quote_symbol}"
            )
            stable_payload = (
                current.min_profit_raw == refined.min_profit_raw
                and current.coinbase_bribe_wei == refined.coinbase_bribe_wei
            )
            current = refined
            if stable_payload and i > 0:
                break
        self._update_csv_profit_fields(row, current)
        return current

    async def _flashbots_simulate(
        self,
        pair: PairContext,
        opp,
        pr: FlashLoanProfitResult,
        fq,
        row: dict,
        gas_gwei: float,
        eth_quote: float,
        target_block: int,
    ) -> Optional[tuple[bytes, FlashLoanProfitResult]]:
        if self.flashbots is None or self.executor is None:
            row["flashbots_ok"] = False
            row["flashbots_error"] = "Flashbots client not initialized"
            return None
        if pr.net_profit_quote < self.args.min_sim_profit_quote:
            row["flashbots_ok"] = False
            row["flashbots_error"] = "below min sim profit"
            logger.info(
                f"[LIVE GUARD] net={pr.net_profit_quote:.2f} below "
                f"minSim={self.args.min_sim_profit_quote:.2f}; skip Flashbots"
            )
            return None
        try:
            gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
            self.executor._validate_gas_cap(gas_params)
            self.executor._validate_firm_quote_freshness(fq)

            current = pr
            tx = self.executor.build_tx(current, fq, gas_params=gas_params)
            raw_tx = self.flashbots.sign_transaction(tx)
            row["tx_hash"] = Web3.keccak(raw_tx).hex()
            row["flashbots_sim_target_block"] = target_block
            row["flashbots_sim_state_block"] = target_block - 1
            started = time.time()
            result = await self.flashbots.simulate_bundle_async([raw_tx], target_block)
            elapsed_ms = (time.time() - started) * 1000
            total_gas_used = self._int_or_none(result.get("totalGasUsed"))
            self._update_flashbots_result_fields(row, result, eth_quote)
            logger.info(
                f"[FLASHBOTS SIM OK] pair={current.pair_name} attempt=1 "
                f"target={target_block} elapsed={elapsed_ms:.0f}ms gasUsed={total_gas_used} "
                f"net={current.net_profit_quote:.4f} "
                f"minProfitRaw={current.min_profit_raw}"
            )

            if total_gas_used is None:
                self.stats.flashbots_errors += 1
                row["flashbots_ok"] = False
                row["flashbots_error"] = "missing totalGasUsed from Flashbots simulation"
                row["submit_status"] = "blocked: missing simulated gas"
                logger.warning("[FLASHBOTS SIM BLOCK] missing totalGasUsed")
                return None

            simulated_gas_cost = pair.calculator.estimate_gas_cost_quote(
                gas_gwei,
                eth_quote,
                total_gas_used,
            )
            simulated_required_quote = (
                simulated_gas_cost
                + current.coinbase_bribe_quote
                + max(0.0, self.args.min_live_profit_quote)
            )
            simulated_required_raw = max(
                0,
                int(simulated_required_quote * 10 ** current.quote_decimals),
            )
            simulated_net = (
                current.gross_profit_quote
                - current.flash_premium_quote
                - simulated_gas_cost
                - current.coinbase_bribe_quote
            )

            self.stats.flashbots_ok += 1
            row["flashbots_ok"] = True
            row["flashbots_error"] = ""
            row["flashbots_elapsed_ms"] = round(elapsed_ms, 2)
            row["flashbots_total_gas_used"] = total_gas_used or ""
            row["simulated_gas_cost_quote"] = simulated_gas_cost
            row["simulated_net_profit_quote"] = simulated_net
            row["simulated_required_token_profit_quote"] = simulated_required_quote
            row["simulated_min_profit_raw"] = simulated_required_raw
            row["simulated_profit_passed"] = simulated_net >= self.args.min_live_profit_quote
            logger.info(
                f"[FLASHBOTS SIM FINAL] pair={current.pair_name} "
                f"gas={simulated_gas_cost:.4f} bribe={current.coinbase_bribe_quote:.4f} "
                f"requiredTokenProfit={simulated_required_quote:.4f} "
                f"requiredRaw={simulated_required_raw} txMinProfitRaw={current.min_profit_raw} "
                f"net={simulated_net:.4f} minLive={self.args.min_live_profit_quote:.4f}"
            )
            if current.min_profit_raw < simulated_required_raw:
                row["submit_status"] = "blocked: minProfit below simulated gas requirement"
                logger.warning(
                    f"[FLASHBOTS SIM BLOCK] pair={current.pair_name} "
                    f"txMinProfitRaw={current.min_profit_raw} "
                    f"requiredRaw={simulated_required_raw}"
                )
                return None
            if simulated_net < self.args.min_live_profit_quote:
                row["submit_status"] = "blocked: below simulated profit"
                return None
            return raw_tx, current
        except Exception as e:
            self.stats.flashbots_errors += 1
            row["flashbots_ok"] = False
            row["flashbots_error"] = str(e)
            logger.warning(f"[FLASHBOTS SIM ERROR] {e}")
            return None

    def _should_direct_submit(self, pr: FlashLoanProfitResult) -> bool:
        if self._local_rpc:
            return False
        if self.flashbots is None or self.executor is None:
            return False
        if self.args.direct_submit_min_net_quote <= 0:
            return False
        return pr.net_profit_quote >= self.args.direct_submit_min_net_quote

    def _build_direct_submit_tx(self, pr: FlashLoanProfitResult, fq, row: dict) -> Optional[bytes]:
        if self.flashbots is None or self.executor is None:
            return None
        try:
            gas_params = self.flashbots.get_gas_params(self.args.priority_fee_gwei)
            self.executor._validate_gas_cap(gas_params)
            self.executor._validate_firm_quote_freshness(fq)
            tx = self.executor.build_tx(pr, fq, gas_params=gas_params)
            raw_tx = self.flashbots.sign_transaction(tx)
            row["tx_hash"] = Web3.keccak(raw_tx).hex()
            row["flashbots_ok"] = "skipped"
            row["flashbots_error"] = "direct submit fast path"
            row["flashbots_resimulated"] = False
            row["simulated_gas_cost_quote"] = pr.gas_cost_quote
            row["simulated_net_profit_quote"] = pr.net_profit_quote
            row["simulated_required_token_profit_quote"] = pr.required_token_profit_quote
            row["simulated_profit_passed"] = True
            logger.warning(
                f"[DIRECT SUBMIT] pair={pr.pair_name} net={pr.net_profit_quote:.4f} "
                f"{pr.quote_symbol} threshold={self.args.direct_submit_min_net_quote:.2f}; "
                "skipping bundle simulation after eth_call OK"
            )
            return raw_tx
        except Exception as e:
            logger.warning(f"[DIRECT SUBMIT ERROR] {e}")
            row["submit_status"] = "blocked: direct submit build error"
            row["flashbots_error"] = str(e)
            return None

    def _submit_best_for_each_target(self, candidates: list[PendingSubmit]) -> None:
        by_target: dict[int, list[PendingSubmit]] = {}
        for candidate in candidates:
            by_target.setdefault(candidate.target_block, []).append(candidate)

        for target_block, target_candidates in by_target.items():
            best = max(target_candidates, key=lambda c: c.guard_net)
            if len(target_candidates) > 1:
                logger.warning(
                    f"[SUBMIT SELECT] target={target_block} choosing best of "
                    f"{len(target_candidates)} flash-loan candidates: "
                    f"pair={best.row.get('pair')} net={best.guard_net:.2f} "
                    f"{best.pr.quote_symbol}"
                )
            for candidate in target_candidates:
                if candidate is best:
                    continue
                candidate.row["submit_status"] = (
                    f"blocked: lower simulated net for target {target_block}; "
                    f"best={best.guard_net:.4f}"
                )
                logger.info(
                    f"[SUBMIT SKIP] target={target_block} lower flash-loan candidate "
                    f"pair={candidate.row.get('pair')} net={candidate.guard_net:.2f} "
                    f"best={best.guard_net:.2f}"
                )
            self._submit(best.raw_tx, best.pr, best.row, target_block=target_block)

    def _submit(self, raw_tx: bytes, pr: FlashLoanProfitResult, row: dict, target_block: int) -> None:
        if self.flashbots is None:
            row["submit_status"] = "error: no flashbots client"
            return
        if self._local_rpc:
            row["submit_status"] = "blocked: local rpc"
            return
        guard_net = self._float_or_default(
            row.get("simulated_net_profit_quote"),
            pr.net_profit_quote,
        )
        if guard_net < self.args.min_live_profit_quote:
            logger.warning(
                f"[SUBMIT BLOCKED] net={guard_net:.2f} {pr.quote_symbol} below "
                f"minLive={self.args.min_live_profit_quote:.2f}"
            )
            row["submit_status"] = "blocked: below min profit"
            return

        self.stats.submissions += 1
        max_target_block = target_block + 1
        current_block = self.flashbots.get_current_block()
        if current_block >= target_block:
            retry_target = target_block + 1
            if current_block < retry_target:
                logger.warning(
                    f"[SUBMIT STALE RETRY] observedBlock={row.get('observed_block')} "
                    f"currentBlock={current_block} originalTarget={target_block}; "
                    f"retrying once for target={retry_target}"
                )
                row["submit_status"] = f"scheduled stale-retry: target {retry_target}"
                target_block = retry_target
                max_target_block = retry_target
            else:
                logger.warning(
                    f"[SUBMIT STALE] observedBlock={row.get('observed_block')} "
                    f"currentBlock={current_block} target={target_block}; skip stale bundle"
                )
                row["submit_status"] = "blocked: stale target"
                return

        current_block = self.flashbots.get_current_block()
        row["submit_current_block"] = current_block
        row["submit_target_block"] = target_block
        ms_until_target = self._estimate_ms_until_target(
            row.get("observed_block"),
            target_block,
        )
        row["submit_ms_until_target_est"] = round(ms_until_target, 0)
        if current_block >= target_block:
            logger.warning(
                f"[SUBMIT STALE] observedBlock={row.get('observed_block')} "
                f"currentBlock={current_block} target={target_block}; skip stale bundle"
            )
            row["submit_status"] = "blocked: stale target"
            return

        logger.warning(
            f"[SUBMIT ENABLED] pair={pr.pair_name} observedBlock={row.get('observed_block')} "
            f"currentBlock={current_block} target={target_block} "
            f"msUntilTarget≈{ms_until_target:.0f} "
            f"secondsAfterBlock={row.get('seconds_after_block')} "
            f"net={guard_net:.2f} {pr.quote_symbol}"
        )
        row["submit_status"] = f"scheduled: target {target_block}"
        asyncio.create_task(
            self._submit_and_wait_background(
                [raw_tx],
                target_block,
                row,
                max_target_block=max_target_block,
            )
        )

    async def _submit_and_wait_background(
        self,
        signed_txs: list[bytes],
        target_block: int,
        row: dict,
        max_target_block: int,
    ) -> None:
        if self.flashbots is None:
            return
        current_target = target_block
        while current_target <= max_target_block:
            current_block = self.flashbots.get_current_block()
            if current_block >= current_target:
                if current_target < max_target_block:
                    next_target = current_target + 1
                    logger.warning(
                        f"[SUBMIT RETRY STALE] currentBlock={current_block} "
                        f"target={current_target}; trying target={next_target}"
                    )
                    current_target = next_target
                    continue
                logger.warning(
                    f"[SUBMIT RETRY STALE] currentBlock={current_block} "
                    f"target={current_target}; no retry target left"
                )
                break
            row["last_submit_target_block"] = current_target
            included = await self.flashbots.send_bundle_once_and_wait(
                signed_txs,
                current_target,
            )
            if included:
                self.stats.inclusions += 1
                row["submit_status"] = f"included: target {current_target}"
                row["submit_finalized_at"] = datetime.now().isoformat(timespec="seconds")
                self._write_csv_row(row)
                logger.info(f"[SUBMIT INCLUDED] target={current_target}")
                return
            if current_target < max_target_block:
                next_target = current_target + 1
                logger.warning(
                    f"[SUBMIT RETRY] target={current_target} missed; "
                    f"retrying once for target={next_target}"
                )
                row["submit_status"] = f"retrying: target {next_target}"
                current_target = next_target
                continue
            break
        self.stats.misses += 1
        row["submit_status"] = f"missed: targets {target_block}-{max_target_block}"
        row["submit_finalized_at"] = datetime.now().isoformat(timespec="seconds")
        self._write_csv_row(row)
        logger.warning("[SUBMIT MISSED]")

    def _base_csv_row(self, pair: PairContext, opp, pr: FlashLoanProfitResult, fq) -> dict:
        now = time.time()
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "observed_block": self._cycle_context.get("observed_block", ""),
            "current_block": self._cycle_context.get("current_block", ""),
            "target_block": self._cycle_context.get("target_block", ""),
            "seconds_after_block": self._cycle_context.get("seconds_after_block", ""),
            "candidate_elapsed_ms": "",
            "pair": pair.name,
            "quote_symbol": pair.quote_symbol,
            "contract": self.contract_addr,
            "taker": self.taker,
            "direction": pr.direction,
            "size_weth": pr.size_weth,
            "screen_est_profit_quote": opp.estimated_profit_usdt,
            "screen_spread_bps": opp.spread_bps,
            "firm_router": fq.router,
            "firm_token_in": _token_sym(fq.token_in),
            "firm_amount_in": fq.amount_in_human,
            "firm_token_out": _token_sym(fq.token_out),
            "firm_amount_out": fq.amount_out_human,
            "firm_expiry": fq.expiry,
            "firm_ttl_seconds": fq.expiry - int(now) if fq.expiry else "",
            "flash_loan_amount_quote": pr.flash_loan_amount_quote,
            "flash_loan_amount_raw": pr.flash_loan_amount_raw,
            "flash_premium_quote": pr.flash_premium_quote,
            "gross_profit_quote": pr.gross_profit_quote,
            "gas_cost_quote": pr.gas_cost_quote,
            "coinbase_bribe_quote": pr.coinbase_bribe_quote,
            "coinbase_bribe_wei": pr.coinbase_bribe_wei,
            "desired_net_profit_quote": pr.desired_net_profit_quote,
            "required_token_profit_quote": pr.required_token_profit_quote,
            "net_profit_quote": pr.net_profit_quote,
            "min_profit_raw": pr.min_profit_raw,
            "weth_amount_raw": pr.weth_amount_raw,
            "uni_legs": self._format_legs(pr),
            "calldata_bytes": "",
            "probe_gas_cost_quote": "",
            "probe_net_profit_quote": "",
            "probe_eth_call_gas_estimate": "",
            "probe_eth_call_elapsed_ms": "",
            "eth_call_ok": "",
            "eth_call_error": "",
            "eth_call_gas_estimate": "",
            "eth_call_gas_over_limit": "",
            "eth_call_elapsed_ms": "",
            "refined_gross_profit_quote": "",
            "refined_gas_cost_quote": "",
            "refined_coinbase_bribe_quote": "",
            "refined_coinbase_bribe_wei": "",
            "refined_desired_net_profit_quote": "",
            "refined_required_token_profit_quote": "",
            "refined_net_profit_quote": "",
            "refined_min_profit_raw": "",
            "flashbots_ok": "",
            "flashbots_error": "",
            "direct_submit_min_net_quote": self.args.direct_submit_min_net_quote,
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
            "flashbots_resimulated": "",
            "flashbots_elapsed_ms": "",
            "flashbots_total_gas_used": "",
            "simulated_gas_cost_quote": "",
            "simulated_net_profit_quote": "",
            "simulated_required_token_profit_quote": "",
            "simulated_min_profit_raw": "",
            "simulated_profit_passed": "",
            "tx_hash": "",
            "submit_current_block": "",
            "submit_target_block": "",
            "submit_ms_until_target_est": "",
            "last_submit_target_block": "",
            "submit_finalized_at": "",
            "submit_status": "not_submitted",
        }

    def _screen_csv_row(self, pair: PairContext, opp) -> dict:
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "observed_block": self._cycle_context.get("observed_block", ""),
            "current_block": self._cycle_context.get("current_block", ""),
            "target_block": self._cycle_context.get("target_block", ""),
            "seconds_after_block": self._cycle_context.get("seconds_after_block", ""),
            "candidate_elapsed_ms": "",
            "pair": pair.name,
            "quote_symbol": pair.quote_symbol,
            "direction": opp.direction,
            "size_weth": opp.size_weth,
            "screen_est_profit_quote": opp.estimated_profit_usdt,
            "screen_spread_bps": opp.spread_bps,
            "native_vwap": opp.native_vwap,
            "uni_vwap": opp.uni_vwap,
        }

    @staticmethod
    def _format_legs(pr: FlashLoanProfitResult) -> str:
        parts = []
        for data in pr.uni_alloc_detail.values():
            weth_raw = int(data.get("weth_raw", 0))
            if weth_raw <= 0:
                continue
            parts.append(f"fee={data.get('fee')} weth_raw={weth_raw}")
        return "; ".join(parts)

    @staticmethod
    def _update_csv_profit_fields(row: dict, pr: FlashLoanProfitResult, prefix: Optional[str] = None) -> None:
        fields = {
            "gross_profit_quote": pr.gross_profit_quote,
            "gas_cost_quote": pr.gas_cost_quote,
            "coinbase_bribe_quote": pr.coinbase_bribe_quote,
            "coinbase_bribe_wei": pr.coinbase_bribe_wei,
            "desired_net_profit_quote": pr.desired_net_profit_quote,
            "required_token_profit_quote": pr.required_token_profit_quote,
            "net_profit_quote": pr.net_profit_quote,
            "min_profit_raw": pr.min_profit_raw,
        }
        for key, value in fields.items():
            row[f"{prefix}_{key}" if prefix else key] = value

    @staticmethod
    def _set_candidate_elapsed(row: dict, started: float) -> None:
        row["candidate_elapsed_ms"] = round((time.time() - started) * 1000, 2)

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
        coinbase_diff = FlashLoanMonitor._int_or_none(result.get("coinbaseDiff"))
        if coinbase_diff is not None:
            row["flashbots_coinbase_diff_wei"] = coinbase_diff
            row["flashbots_coinbase_diff_quote"] = (
                coinbase_diff / 10 ** WETH_DECIMALS * eth_price_quote
            )

        results = result.get("results") or []
        if not results:
            return
        tx_result = results[0] or {}
        tx_coinbase_diff = FlashLoanMonitor._int_or_none(tx_result.get("coinbaseDiff"))
        eth_sent = FlashLoanMonitor._int_or_none(tx_result.get("ethSentToCoinbase"))
        gas_fees = FlashLoanMonitor._int_or_none(tx_result.get("gasFees"))
        gas_used = FlashLoanMonitor._int_or_none(tx_result.get("gasUsed"))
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

    def _write_csv_row(self, row: dict) -> None:
        if not self.args.csv_path:
            return
        self._append_csv_row(self.args.csv_path, row)

    @staticmethod
    def _append_csv_row(path: str, row: dict) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        exists = os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(row.keys()))
            if not exists:
                writer.writeheader()
            writer.writerow(row)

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

    @staticmethod
    def _is_local_rpc(url: str) -> bool:
        host = urlparse(url).hostname or ""
        return host in {"127.0.0.1", "localhost", "::1"}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Continuous generic flash-loan arbitrage monitor")
    parser.add_argument(
        "--contract",
        default="",
        help="NativeUniFlashLoanArb address. Defaults to FLASHLOAN_ARBITRAGE_CONTRACT_ADDRESS.",
    )
    parser.add_argument("--taker", default="", help="fallback firm quote taker before contract deployment")
    parser.add_argument(
        "--simulate",
        choices=["eth-call", "flashbots", "both", "none", "off"],
        default="eth-call",
    )
    parser.add_argument("--no-eval", action="store_true", help="skip Native firm quote and tx simulation")
    parser.add_argument("--submit", action="store_true", help="submit after simulations pass")
    parser.add_argument(
        "--mode",
        choices=["block", "fixed"],
        default=os.environ.get("FLASHLOAN_MODE", "block"),
        help="block waits for new blocks and samples near next block; fixed uses a plain interval.",
    )
    parser.add_argument(
        "--pre-block-seconds",
        type=float,
        default=float(os.environ.get("FLASHLOAN_PRE_BLOCK_SECONDS", "8.5")),
    )
    parser.add_argument(
        "--block-seconds",
        type=float,
        default=float(os.environ.get("FLASHLOAN_BLOCK_SECONDS", "12")),
    )
    parser.add_argument(
        "--block-poll-seconds",
        type=float,
        default=float(os.environ.get("FLASHLOAN_BLOCK_POLL_SECONDS", "0.5")),
    )
    parser.add_argument("--interval-seconds", type=float, default=ORDERBOOK_POLL_INTERVAL)
    parser.add_argument("--max-cycles", type=int, default=0, help="0 means run forever")
    parser.add_argument("--stats-every", type=int, default=10)
    parser.add_argument("--priority-fee-gwei", type=float, default=3.0)
    parser.add_argument(
        "--screen-gas-limit",
        type=int,
        default=int(os.environ.get("FLASHLOAN_SCREEN_GAS_LIMIT", str(FLASHLOAN_GAS_LIMIT))),
    )
    parser.add_argument(
        "--min-sim-profit-quote",
        type=float,
        default=float(os.environ.get("FLASHLOAN_MIN_SIM_PROFIT_QUOTE", "-5")),
    )
    parser.add_argument(
        "--min-live-profit-quote",
        type=float,
        default=float(os.environ.get("FLASHLOAN_MIN_LIVE_PROFIT_QUOTE", str(float(MIN_PROFIT_QUOTE)))),
    )
    parser.add_argument(
        "--gas-refine-iterations",
        type=int,
        default=int(os.environ.get("FLASHLOAN_GAS_REFINE_ITERATIONS", "2")),
    )
    parser.add_argument(
        "--min-firm-quote-size-weth",
        type=float,
        default=float(os.environ.get("FLASHLOAN_MIN_FIRM_QUOTE_SIZE_WETH", "0.001")),
        help="Skip Native firm quote for flash-loan candidates smaller than this WETH size.",
    )
    parser.add_argument(
        "--direct-submit-min-net-quote",
        type=float,
        default=float(os.environ.get("FLASHLOAN_DIRECT_SUBMIT_MIN_NET_QUOTE", "0")),
        help=(
            "When live submit is enabled, skip bundle simulation and submit directly "
            "after eth_call succeeds if refined net profit is at least this quote amount. "
            "Set <=0 to disable."
        ),
    )
    parser.add_argument(
        "--full-refresh-seconds",
        type=float,
        default=float(os.environ.get("FLASHLOAN_FULL_REFRESH_SECONDS", "120")),
    )
    parser.add_argument(
        "--full-refresh-offset-seconds",
        type=float,
        default=float(os.environ.get("FLASHLOAN_FULL_REFRESH_OFFSET_SECONDS", "4.5")),
        help="After a new block, wait this long before starting background full refresh.",
    )
    parser.add_argument(
        "--csv-path",
        default="reports/flashloan_opportunities.csv",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    _setup_logging(args.log_level)
    raise SystemExit(asyncio.run(FlashLoanMonitor(args).run()))


if __name__ == "__main__":
    main()
