"""
callback_curve_router_monitor.py - Live-capable monitor for Curve router callback.

This is an independent Curve-enabled path. It does not modify or depend on the
currently running same-quote router callback live process.
"""

from __future__ import annotations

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
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from eth_account import Account
from web3 import Web3

from config.settings import (
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIVATE_KEY,
    PRIORITY_FEE_GWEI,
    SLIPPAGE_BPS,
)
from executor.callback_curve_router_executor import CallbackCurveRouterExecutor
from executor.flashbots_client import FlashbotsClient
from feeds.curve_3pool import Curve3PoolQuoter
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_curve_router_detector import CallbackCurveRouterDetector, CurveRouteOpportunity
from optimizer.callback_curve_router_profit_calculator import (
    CallbackCurveRouterProfitCalculator,
    CurveRouterProfitResult,
)
from optimizer.callback_profit_calculator import CallbackProfitCalculator

logger = logging.getLogger(__name__)

CSV_FIELDS = [
    "timestamp",
    "observed_block",
    "target_block",
    "final_quote",
    "opposite_quote",
    "route",
    "leg_count",
    "screen_size_weth",
    "screen_net_quote",
    "screen_opposite_fraction",
    "exact_size_weth",
    "native_final_in",
    "native_opposite_in",
    "same_quote_out",
    "opposite_quote_out",
    "same_quote_profit",
    "opposite_quote_profit",
    "curve_converted_out",
    "gross_profit_quote",
    "gas_cost_quote",
    "coinbase_bribe_quote",
    "net_profit_quote",
    "min_profit_quote",
    "self_funding",
    "eth_call_ok",
    "eth_call_gas_estimate",
    "bundle_sim_ok",
    "bundle_sim_gas_used",
    "tx_hash",
    "bundle_hashes",
    "raw_tx_path",
    "diag_expected_coinbase_bribe_wei",
    "submitted",
    "included",
    "stale",
    "reason",
    "submit_ms_until_target",
    "cycle_ms",
]


@dataclass
class CurvePairContext:
    final_quote_symbol: str
    opposite_quote_symbol: str
    final_quote_address: str
    final_quote_decimals: int
    final_native: NativeRFQClient
    opposite_native: NativeRFQClient
    same_uni: UniswapV3Monitor
    opposite_uni: UniswapV3Monitor
    detector: CallbackCurveRouterDetector
    calculator: CallbackCurveRouterProfitCalculator


@dataclass
class ReadyCandidate:
    pair: CurvePairContext
    opportunity: CurveRouteOpportunity
    profit: CurveRouterProfitResult
    tx: dict
    raw_tx: bytes
    eth_call_gas: int
    sim_gas: Optional[int]
    sim_ok: bool
    reason: str
    cycle_ms: float


def _setup_logging(level: str, label: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_curve_router_live_{label}_{stamp}.log"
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
    latest = "logs/callback_curve_router_live_latest.log"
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
    cost_gas_gwei = (base_fee * 1.01 + priority) / 1e9
    eth_quote = uni.get_spot_price()
    if eth_quote <= 0:
        raise ValueError("Uniswap spot price not available")
    return cost_gas_gwei, eth_quote


def _self_funding(pr: CurveRouterProfitResult) -> bool:
    return pr.same_quote_profit >= 0 and pr.opposite_quote_profit >= 0


class CallbackCurveRouterMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.curve = Curve3PoolQuoter(ETH_RPC_HTTP)
        self.fb: Optional[FlashbotsClient] = None
        self.executor: Optional[CallbackCurveRouterExecutor] = None
        self.stop = asyncio.Event()
        self.pairs = self._build_pairs()
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None
        self._block_seen_times: dict[int, float] = {}
        self._background_tasks: set[asyncio.Task] = set()
        self._csv_file = None
        self._csv_writer = None
        self._diagnostics_dir = os.path.join("diagnostics", "curve_router_bundles")
        self._bloxroute_trace_count = 0
        self.stats = {
            "cycles": 0,
            "opps": 0,
            "firm": 0,
            "self_fail": 0,
            "eth_ok": 0,
            "eth_err": 0,
            "sim_ok": 0,
            "sim_err": 0,
            "submit": 0,
            "included": 0,
            "missed": 0,
            "stale": 0,
        }

    def _build_pairs(self) -> list[CurvePairContext]:
        cfgs = {cfg["quote_symbol"]: cfg for cfg in CALLBACK_PAIR_CONFIGS}
        usdt = cfgs["USDT"]
        usdc = cfgs["USDC"]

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
        pairs = [
            CurvePairContext(
                final_quote_symbol="USDT",
                opposite_quote_symbol="USDC",
                final_quote_address=usdt["quote_address"],
                final_quote_decimals=usdt["quote_decimals"],
                final_native=native_usdt,
                opposite_native=native_usdc,
                same_uni=uni_usdt,
                opposite_uni=uni_usdc,
                detector=CallbackCurveRouterDetector(
                    native_usdt,
                    native_usdc,
                    uni_usdt,
                    uni_usdc,
                    self.curve,
                    "USDT",
                    "USDC",
                    chunk_size_weth=self.args.curve_chunk_size_weth,
                    curve_table_points=self.args.curve_table_points,
                ),
                calculator=CallbackCurveRouterProfitCalculator(
                    native_usdt,
                    native_usdc,
                    uni_usdt,
                    uni_usdc,
                    self.curve,
                    usdt["quote_address"],
                    usdt["quote_decimals"],
                    "USDT",
                    "USDC",
                ),
            ),
            CurvePairContext(
                final_quote_symbol="USDC",
                opposite_quote_symbol="USDT",
                final_quote_address=usdc["quote_address"],
                final_quote_decimals=usdc["quote_decimals"],
                final_native=native_usdc,
                opposite_native=native_usdt,
                same_uni=uni_usdc,
                opposite_uni=uni_usdt,
                detector=CallbackCurveRouterDetector(
                    native_usdc,
                    native_usdt,
                    uni_usdc,
                    uni_usdt,
                    self.curve,
                    "USDC",
                    "USDT",
                    chunk_size_weth=self.args.curve_chunk_size_weth,
                    curve_table_points=self.args.curve_table_points,
                ),
                calculator=CallbackCurveRouterProfitCalculator(
                    native_usdc,
                    native_usdt,
                    uni_usdc,
                    uni_usdt,
                    self.curve,
                    usdc["quote_address"],
                    usdc["quote_decimals"],
                    "USDC",
                    "USDT",
                ),
            ),
        ]
        if self.args.final_quote:
            pairs = [p for p in pairs if p.final_quote_symbol == self.args.final_quote]
        return pairs

    async def run(self) -> int:
        self._install_signal_handlers()
        self.fb = FlashbotsClient()
        self.executor = CallbackCurveRouterExecutor(
            self.fb,
            Web3.to_checksum_address(self.args.contract),
            curve_slippage_bps=self.args.curve_slippage_bps,
        )
        os.makedirs("reports", exist_ok=True)
        csv_path = self.args.csv_path or (
            "reports/callback_curve_router_live_"
            + datetime.now().strftime("%Y%m%d_%H%M%S")
            + ".csv"
        )
        self._csv_file = open(csv_path, "a", newline="", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=CSV_FIELDS)
        if self._csv_file.tell() == 0:
            self._csv_writer.writeheader()
            self._csv_file.flush()

        log_path = _setup_logging(self.args.log_level, self.args.log_label)
        logger.info("=" * 72)
        logger.info("CALLBACK CURVE ROUTER LIVE MONITOR")
        logger.info("  wallet           : %s", _wallet_address())
        logger.info("  contract         : %s", self.args.contract)
        logger.info("  submit           : %s", self.args.submit)
        logger.info("  skipBundleSim    : %s", self.args.skip_bundle_sim)
        logger.info("  finalQuote       : %s", self.args.final_quote or "all")
        logger.info("  preBlockSeconds  : %.2f", self.args.pre_block_seconds)
        logger.info("  screenCostGas    : %d", self.args.screen_cost_gas_units)
        logger.info("  txGasLimit       : %d", self.args.tx_gas_limit)
        logger.info("  minSubmitNet     : %.4f quote", self.args.min_submit_net_quote)
        logger.info("  curveSlippageBps : %d", self.args.curve_slippage_bps)
        logger.info("  log              : %s", log_path)
        logger.info("  csv              : %s", csv_path)
        logger.info("=" * 72)

        try:
            await self._initialize()
            await self._block_loop()
        finally:
            await self._close()
        return 0

    async def _initialize(self) -> None:
        logger.info("Curve 3pool tokens: %s", await asyncio.to_thread(self.curve.verify_3pool_tokens))
        await asyncio.gather(
            *(native.update_orderbook() for native in self._unique_natives()),
            *(uni.initialize() for uni in self._unique_unis()),
        )
        self._last_full_refresh = time.time()
        for pair in self.pairs:
            logger.info(
                "[%s] same=%s opposite=%s",
                pair.final_quote_symbol,
                " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.final_quote_symbol}/WETH"
                    for p in pair.same_uni.pool_summary()
                ),
                " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.opposite_quote_symbol}/WETH"
                    for p in pair.opposite_uni.pool_summary()
                ),
            )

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
                await asyncio.sleep(0.2)

    async def _run_cycle(self, observed_block: int) -> None:
        started = time.time()
        self.stats["cycles"] += 1
        await self._maybe_full_refresh()
        await asyncio.gather(*(uni.refresh_light_state() for uni in self._unique_unis()))
        await asyncio.gather(*(native.update_orderbook() for native in self._unique_natives()))

        price_uni = next((p.same_uni for p in self.pairs if p.same_uni.is_ready()), self.pairs[0].same_uni)
        gas_gwei, eth_quote = _gas_and_eth_price(self.w3, price_uni, self.args.priority_fee_gwei)
        screen_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=self.args.screen_cost_gas_units,
        )

        evals = await asyncio.gather(
            *[
                self._evaluate_pair(pair, observed_block, gas_gwei, eth_quote, screen_gas_cost, started)
                for pair in self.pairs
            ],
            return_exceptions=True,
        )
        ready = []
        for item in evals:
            if isinstance(item, ReadyCandidate):
                ready.append(item)
            elif isinstance(item, list):
                ready.extend(candidate for candidate in item if isinstance(candidate, ReadyCandidate))
            elif isinstance(item, Exception):
                logger.warning("[CURVE EVAL ERROR] %s", item)

        if self.args.submit and ready:
            await self._submit_ready(ready, observed_block, started)

        logger.info(
            "[STATS] cycles=%d opps=%d firm=%d selfFail=%d ethOk=%d ethErr=%d "
            "simOk=%d simErr=%d submit=%d included=%d missed=%d stale=%d",
            self.stats["cycles"],
            self.stats["opps"],
            self.stats["firm"],
            self.stats["self_fail"],
            self.stats["eth_ok"],
            self.stats["eth_err"],
            self.stats["sim_ok"],
            self.stats["sim_err"],
            self.stats["submit"],
            self.stats["included"],
            self.stats["missed"],
            self.stats["stale"],
        )
        logger.info("[CYCLE] block=%d done in %.0fms", observed_block, (time.time() - started) * 1000)

    async def _evaluate_pair(
        self,
        pair: CurvePairContext,
        observed_block: int,
        gas_gwei: float,
        eth_quote: float,
        screen_gas_cost: float,
        started: float,
    ) -> Optional[ReadyCandidate]:
        assert self.executor is not None and self.fb is not None
        opp = pair.detector.find_best_candidate(screen_gas_cost)
        if opp is None:
            self._write_row(observed_block, observed_block + 1, pair, None, None, False, None, False, "", started)
            return None

        logger.info(
            "[CURVE BEST] final=%s size=%.4fW screenNet=%.4f route=%s",
            pair.final_quote_symbol,
            opp.size_weth,
            opp.estimated_profit_quote,
            opp.route_summary,
        )
        if opp.estimated_profit_quote < self.args.min_screen_net_quote:
            self._write_row(observed_block, observed_block + 1, pair, opp, None, False, None, False, "screen_below_threshold", started)
            return None

        if self.args.same_nonce_size_variants:
            return await self._evaluate_pair_size_variants(
                pair,
                opp,
                observed_block,
                gas_gwei,
                eth_quote,
                screen_gas_cost,
                started,
            )

        return await self._evaluate_opportunity_exact(
            pair,
            opp,
            observed_block,
            gas_gwei,
            eth_quote,
            started,
            reason_prefix="skip_bundle_sim",
        )

    async def _evaluate_pair_size_variants(
        self,
        pair: CurvePairContext,
        best_opp: CurveRouteOpportunity,
        observed_block: int,
        gas_gwei: float,
        eth_quote: float,
        screen_gas_cost: float,
        started: float,
    ) -> list[ReadyCandidate]:
        multipliers = self._size_variant_multipliers() or [1.0]
        variant_opps: list[tuple[float, CurveRouteOpportunity]] = []
        seen_sizes: set[float] = set()
        for multiplier in multipliers:
            size_weth = round(max(0.000001, best_opp.size_weth * multiplier), 8)
            if size_weth in seen_sizes:
                continue
            seen_sizes.add(size_weth)
            opp = pair.detector.opportunity_for_size(size_weth, screen_gas_cost)
            if opp is None:
                logger.info(
                    "[CURVE VARIANT SKIP] final=%s multiplier=%.4f size=%.8f reason=no_quote",
                    pair.final_quote_symbol,
                    multiplier,
                    size_weth,
                )
                continue
            logger.info(
                "[CURVE VARIANT] final=%s multiplier=%.4f size=%.4fW screenNet=%.4f route=%s",
                pair.final_quote_symbol,
                multiplier,
                opp.size_weth,
                opp.estimated_profit_quote,
                opp.route_summary,
            )
            if opp.estimated_profit_quote < self.args.min_screen_net_quote:
                self._write_row(
                    observed_block,
                    observed_block + 1,
                    pair,
                    opp,
                    None,
                    False,
                    None,
                    False,
                    f"variant_{multiplier:g}_screen_below_threshold",
                    started,
                )
                continue
            variant_opps.append((multiplier, opp))

        results = await asyncio.gather(
            *[
                self._evaluate_opportunity_exact(
                    pair,
                    opp,
                    observed_block,
                    gas_gwei,
                    eth_quote,
                    started,
                    reason_prefix=f"size_variant_{multiplier:g}",
                )
                for multiplier, opp in variant_opps
            ],
            return_exceptions=True,
        )
        ready: list[ReadyCandidate] = []
        for item in results:
            if isinstance(item, ReadyCandidate):
                ready.append(item)
            elif isinstance(item, Exception):
                logger.warning("[CURVE VARIANT EVAL ERROR] final=%s err=%s", pair.final_quote_symbol, item)
        return ready

    async def _evaluate_opportunity_exact(
        self,
        pair: CurvePairContext,
        opp: CurveRouteOpportunity,
        observed_block: int,
        gas_gwei: float,
        eth_quote: float,
        started: float,
        reason_prefix: str,
    ) -> Optional[ReadyCandidate]:
        self.stats["opps"] += 1
        pr = await pair.calculator.evaluate(
            opp,
            Web3.to_checksum_address(self.args.contract),
            gas_gwei,
            eth_quote,
            gas_units=self.args.screen_cost_gas_units,
            min_live_profit_quote=self.args.min_live_profit_quote,
        )
        if pr is None:
            self._write_row(observed_block, observed_block + 1, pair, opp, None, False, None, False, "firm_quote_failed", started)
            return None
        self.stats["firm"] += 1

        if not _self_funding(pr):
            self.stats["self_fail"] += 1
            logger.info(
                "[CURVE SKIP] final=%s not self-funding sameProfit=%.6f oppositeProfit=%.6f",
                pair.final_quote_symbol,
                pr.same_quote_profit,
                pr.opposite_quote_profit,
            )
            self._write_row(observed_block, observed_block + 1, pair, opp, pr, False, None, False, "not_self_funding", started)
            return None

        eth_call = await self._eth_call_profit(pr)
        if eth_call is None:
            self.stats["eth_err"] += 1
            self._write_row(observed_block, observed_block + 1, pair, opp, pr, False, None, False, "eth_call_1_failed", started)
            return None
        self.stats["eth_ok"] += 1

        refined = pair.calculator.reprice_existing(
            pr,
            gas_gwei,
            eth_quote,
            eth_call["gas_estimate"] or self.args.tx_gas_limit,
            self.args.min_live_profit_quote,
        )
        final_call = await self._eth_call_profit(refined)
        if final_call is None:
            self.stats["eth_err"] += 1
            self._write_row(observed_block, observed_block + 1, pair, opp, refined, False, eth_call["gas_estimate"], False, "eth_call_final_failed", started)
            return None
        self.stats["eth_ok"] += 1

        if refined.net_profit_quote < self.args.min_submit_net_quote:
            logger.info(
                "[CURVE SKIP] final=%s refinedNet=%.4f below minSubmit=%.4f",
                pair.final_quote_symbol,
                refined.net_profit_quote,
                self.args.min_submit_net_quote,
            )
            self._write_row(observed_block, observed_block + 1, pair, opp, refined, True, final_call["gas_estimate"], False, "net_below_submit", started)
            return None

        gas_params = self.fb.get_gas_params(self.args.priority_fee_gwei)
        tx = self.executor.build_tx(
            refined,
            gas_params=gas_params,
            gas_limit=self.args.tx_gas_limit,
        )
        raw_tx = self.fb.sign_transaction(tx)
        sim_gas = None
        sim_ok = False
        reason = reason_prefix

        if not self.args.skip_bundle_sim:
            target_block = observed_block + 1
            try:
                sim = await self.fb.simulate_bundle_async([raw_tx], target_block=target_block)
                sim_gas = int(sim.get("totalGasUsed") or 0) or None
                self.stats["sim_ok"] += 1
                sim_ok = True
                if sim_gas:
                    refined = pair.calculator.reprice_existing(
                        refined,
                        gas_gwei,
                        eth_quote,
                        sim_gas,
                        self.args.min_live_profit_quote,
                    )
                    final_call = await self._eth_call_profit(refined)
                    if final_call is None or refined.net_profit_quote < self.args.min_submit_net_quote:
                        self._write_row(observed_block, target_block, pair, opp, refined, False, sim_gas, True, "sim_reprice_guard", started)
                        return None
                    tx = self.executor.build_tx(
                        refined,
                        gas_params=gas_params,
                        gas_limit=self.args.tx_gas_limit,
                    )
                    raw_tx = self.fb.sign_transaction(tx)
                reason = "bundle_sim_ok"
            except Exception as exc:
                self.stats["sim_err"] += 1
                if refined.net_profit_quote < self.args.direct_submit_min_net_quote:
                    logger.warning("[CURVE SIM ERROR] %s", exc)
                    self._write_row(observed_block, observed_block + 1, pair, opp, refined, True, final_call["gas_estimate"], False, f"sim_error:{exc}", started)
                    return None
                logger.warning(
                    "[CURVE SIM ERROR FALLBACK DIRECT] final=%s net=%.4f err=%s",
                    pair.final_quote_symbol,
                    refined.net_profit_quote,
                    exc,
                )
                reason = "sim_error_direct_fallback"

        self._write_row(observed_block, observed_block + 1, pair, opp, refined, True, sim_gas or final_call["gas_estimate"], sim_ok, reason, started)
        return ReadyCandidate(
            pair=pair,
            opportunity=opp,
            profit=refined,
            tx=tx,
            raw_tx=raw_tx,
            eth_call_gas=final_call["gas_estimate"] or 0,
            sim_gas=sim_gas,
            sim_ok=sim_ok,
            reason=reason,
            cycle_ms=(time.time() - started) * 1000,
        )

    async def _eth_call_profit(self, pr: CurveRouterProfitResult) -> Optional[dict]:
        assert self.executor is not None
        calldata = self.executor.build_calldata(pr)
        value = sum(leg.firm_quote.value for leg in pr.legs) + pr.coinbase_bribe_wei
        call_tx = {
            "from": Web3.to_checksum_address(_wallet_address()),
            "to": Web3.to_checksum_address(self.args.contract),
            "data": calldata,
            "value": value,
        }
        started = time.time()
        try:
            await asyncio.to_thread(self.w3.eth.call, call_tx, "latest")
            gas_estimate = await asyncio.to_thread(self.w3.eth.estimate_gas, call_tx)
            logger.info(
                "[CURVE ETH_CALL OK] legs=%d gas=%s elapsed=%.0fms net=%.4f minProfit=%.4f",
                len(pr.legs),
                gas_estimate,
                (time.time() - started) * 1000,
                pr.net_profit_quote,
                pr.min_profit_quote,
            )
            return {
                "gas_estimate": int(gas_estimate),
                "elapsed_ms": (time.time() - started) * 1000,
            }
        except Exception as exc:
            logger.warning("[CURVE ETH_CALL ERROR] %s", exc)
            return None

    async def _submit_ready(
        self,
        ready: list[ReadyCandidate],
        observed_block: int,
        started: float,
    ) -> None:
        assert self.fb is not None and self.executor is not None
        target_block = observed_block + 1
        current_block = self.w3.eth.block_number
        if current_block >= target_block:
            self.stats["stale"] += len(ready)
            logger.warning(
                "[CURVE SUBMIT STALE] observed=%d current=%d target=%d candidates=%d",
                observed_block,
                current_block,
                target_block,
                len(ready),
            )
            for candidate in ready:
                self._write_row(
                    observed_block,
                    target_block,
                    candidate.pair,
                    candidate.opportunity,
                    candidate.profit,
                    True,
                    candidate.sim_gas or candidate.eth_call_gas,
                    candidate.sim_ok,
                    "submit_stale",
                    started,
                    stale=True,
                )
            return

        if self.args.same_nonce_size_variants:
            await self._submit_same_nonce_size_variants(ready, observed_block, started)
            return

        selected = sorted(ready, key=lambda c: c.profit.net_profit_quote, reverse=True)
        if self.args.submit_mode == "best":
            selected = selected[:1]

        gas_params = self.fb.get_gas_params(self.args.priority_fee_gwei)
        first_nonce = self.fb.w3.eth.get_transaction_count(self.fb.account.address, "pending")
        signed_by_candidate: list[tuple[ReadyCandidate, bytes]] = []
        for offset, candidate in enumerate(selected):
            tx = self.executor.build_tx(
                candidate.profit,
                nonce=first_nonce + offset,
                gas_params=gas_params,
                gas_limit=self.args.tx_gas_limit,
            )
            signed_by_candidate.append((candidate, self.fb.sign_transaction(tx)))

        ms_until = self._ms_until_target(observed_block)
        if self.args.submit_mode == "bundle-all" and len(selected) > 1:
            logger.warning(
                "[CURVE SUBMIT] bundle-all selected=%d target=%d msUntilTarget=%.0f",
                len(selected),
                target_block,
                ms_until,
            )
            signed = [raw_tx for _, raw_tx in signed_by_candidate]
            self.stats["submit"] += 1
            result = await self._send_curve_bundle_once_and_wait(signed, target_block)
            included = bool(result["included"])
            self.stats["included" if included else "missed"] += 1
            raw_path = self._save_bundle_diagnostic_file(
                signed,
                target_block,
                "bundle_all",
                selected,
                result,
            )
            if not included:
                self._start_background_task(
                    self._diagnose_missed_bundle(
                        signed,
                        target_block,
                        f"bundle_all:{len(selected)}tx",
                        expected_coinbase_bribe_wei=sum(c.profit.coinbase_bribe_wei for c in selected),
                        txs=[c.tx for c in selected],
                        bundle_hashes=result["bundle_hashes"],
                        bloxroute_bundle_hashes=result.get("bloxroute_bundle_hashes", []),
                        raw_tx_path=raw_path,
                    )
                )
            for candidate, _ in signed_by_candidate:
                self._write_row(
                    observed_block,
                    target_block,
                    candidate.pair,
                    candidate.opportunity,
                    candidate.profit,
                    True,
                    candidate.sim_gas or candidate.eth_call_gas,
                    candidate.sim_ok,
                    "bundle_all_submit_result",
                    started,
                    submitted=True,
                    included=included,
                    submit_ms_until_target=ms_until,
                    tx_hash=",".join(result["tx_hashes"]),
                    bundle_hashes=",".join(result["bundle_hashes"]),
                    raw_tx_path=raw_path,
                    expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                )
            return

        candidate, raw_tx = signed_by_candidate[0]
        logger.warning(
            "[CURVE SUBMIT] final=%s target=%d msUntilTarget=%.0f net=%.4f route=%s reason=%s",
            candidate.pair.final_quote_symbol,
            target_block,
            ms_until,
            candidate.profit.net_profit_quote,
            candidate.opportunity.route_summary,
            candidate.reason,
        )
        self.stats["submit"] += 1
        result = await self._send_curve_bundle_once_and_wait([raw_tx], target_block)
        included = bool(result["included"])
        self.stats["included" if included else "missed"] += 1
        raw_path = self._save_bundle_diagnostic_file(
            [raw_tx],
            target_block,
            candidate.pair.final_quote_symbol,
            [candidate],
            result,
        )
        if not included:
            tx_hash = Web3.keccak(raw_tx).hex()
            self._start_background_task(
                self._diagnose_missed_bundle(
                    [raw_tx],
                    target_block,
                    f"{candidate.pair.final_quote_symbol}:{tx_hash}",
                    expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                    txs=[candidate.tx],
                    bundle_hashes=result["bundle_hashes"],
                    bloxroute_bundle_hashes=result.get("bloxroute_bundle_hashes", []),
                    raw_tx_path=raw_path,
                )
            )
        self._write_row(
            observed_block,
            target_block,
            candidate.pair,
            candidate.opportunity,
            candidate.profit,
            True,
            candidate.sim_gas or candidate.eth_call_gas,
            candidate.sim_ok,
            "submit_result",
            started,
            submitted=True,
            included=included,
            submit_ms_until_target=ms_until,
            tx_hash=",".join(result["tx_hashes"]),
            bundle_hashes=",".join(result["bundle_hashes"]),
            raw_tx_path=raw_path,
            expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
        )

    async def _submit_same_nonce_size_variants(
        self,
        ready: list[ReadyCandidate],
        observed_block: int,
        started: float,
    ) -> None:
        assert self.fb is not None and self.executor is not None
        target_block = observed_block + 1
        best = max(ready, key=lambda c: c.profit.net_profit_quote)
        selected = [
            candidate
            for candidate in ready
            if candidate.pair.final_quote_symbol == best.pair.final_quote_symbol
        ]
        selected = sorted(selected, key=lambda c: c.profit.size_weth, reverse=True)
        max_variants = len(self._size_variant_multipliers()) or len(selected)
        selected = selected[:max_variants]
        if not selected:
            return

        gas_params = self.fb.get_gas_params(self.args.priority_fee_gwei)
        nonce = self.fb.w3.eth.get_transaction_count(self.fb.account.address, "pending")
        signed_by_candidate: list[tuple[ReadyCandidate, dict, bytes]] = []
        for candidate in selected:
            tx = self.executor.build_tx(
                candidate.profit,
                nonce=nonce,
                gas_params=gas_params,
                gas_limit=self.args.tx_gas_limit,
            )
            signed_by_candidate.append((candidate, tx, self.fb.sign_transaction(tx)))

        ms_until = self._ms_until_target(observed_block)
        logger.warning(
            "[CURVE SAME NONCE VARIANTS SUBMIT] final=%s target=%d nonce=%d variants=%d "
            "msUntilTarget=%.0f sizes=%s nets=%s",
            best.pair.final_quote_symbol,
            target_block,
            nonce,
            len(signed_by_candidate),
            ms_until,
            ",".join(f"{c.profit.size_weth:.6f}W" for c, _, _ in signed_by_candidate),
            ",".join(f"{c.profit.net_profit_quote:.4f}" for c, _, _ in signed_by_candidate),
        )

        self.stats["submit"] += len(signed_by_candidate)
        submit_results_raw = await asyncio.gather(
            *[
                self._send_curve_bundle_once_and_wait([raw_tx], target_block)
                for _, _, raw_tx in signed_by_candidate
            ],
            return_exceptions=True,
        )
        normalized_results: list[dict] = []
        for (candidate, _, raw_tx), item in zip(signed_by_candidate, submit_results_raw):
            tx_hash = Web3.keccak(raw_tx).hex()
            if isinstance(item, Exception):
                logger.warning(
                    "[CURVE VARIANT SUBMIT ERROR] final=%s size=%.6f txHash=%s err=%s",
                    candidate.pair.final_quote_symbol,
                    candidate.profit.size_weth,
                    tx_hash,
                    item,
                )
                normalized_results.append(
                    {
                        "included": False,
                        "tx_hashes": [tx_hash],
                        "bundle_hashes": [],
                        "bloxroute_bundle_hashes": [],
                        "submissions": [],
                    }
                )
            else:
                normalized_results.append(item)

        included_any = any(bool(result.get("included")) for result in normalized_results)
        self.stats["included" if included_any else "missed"] += 1

        for (candidate, tx, raw_tx), result in zip(signed_by_candidate, normalized_results):
            raw_path = self._save_bundle_diagnostic_file(
                [raw_tx],
                target_block,
                f"{candidate.pair.final_quote_symbol}_variant_{candidate.profit.size_weth:.6f}",
                [candidate],
                result,
            )
            if not result.get("included"):
                tx_hash = Web3.keccak(raw_tx).hex()
                self._start_background_task(
                    self._diagnose_missed_bundle(
                        [raw_tx],
                        target_block,
                        f"{candidate.pair.final_quote_symbol}:{tx_hash}",
                        expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                        txs=[tx],
                        bundle_hashes=result.get("bundle_hashes", []),
                        bloxroute_bundle_hashes=result.get("bloxroute_bundle_hashes", []),
                        raw_tx_path=raw_path,
                    )
                )
            self._write_row(
                observed_block,
                target_block,
                candidate.pair,
                candidate.opportunity,
                candidate.profit,
                True,
                candidate.sim_gas or candidate.eth_call_gas,
                candidate.sim_ok,
                "same_nonce_variant_submit_result",
                started,
                submitted=True,
                included=bool(result.get("included")),
                submit_ms_until_target=ms_until,
                tx_hash=",".join(result.get("tx_hashes", [])),
                bundle_hashes=",".join(result.get("bundle_hashes", [])),
                raw_tx_path=raw_path,
                expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
            )

    async def _send_curve_bundle_once_and_wait(
        self,
        signed_txs: list[bytes],
        target_block: int,
    ) -> dict:
        assert self.fb is not None
        tx_hashes = [Web3.keccak(tx).hex() for tx in signed_txs]
        logger.info(
            "Submitting curve router one-block bundle target=%d txHashes=%s",
            target_block,
            ",".join(tx_hashes),
        )
        submitted_results = await asyncio.gather(
            self.fb.send_bundle_all_async(signed_txs, target_block),
            self.fb.send_bloxroute_bundle_async(signed_txs, target_block),
            return_exceptions=False,
        )
        submissions = submitted_results[0]
        bloxroute_submission = submitted_results[1]
        if bloxroute_submission is not None:
            submissions = [*submissions, bloxroute_submission]
        bundle_hashes = list(
            dict.fromkeys(
                str(item.get("bundle_hash", ""))
                for item in submissions
                if item and item.get("bundle_hash")
            )
        )
        if not submissions:
            logger.warning("[CURVE SUBMIT ERROR] no relay accepted target=%d", target_block)
            return {
                "included": False,
                "tx_hashes": tx_hashes,
                "bundle_hashes": bundle_hashes,
                "bloxroute_bundle_hashes": [],
                "submissions": [],
            }

        loop = asyncio.get_event_loop()

        async def _wait_flashbots_like(submission: dict) -> bool:
            relay = submission.get("relay", "")
            result = submission.get("result")
            try:
                await loop.run_in_executor(None, result.wait)
                receipts = await loop.run_in_executor(None, result.receipts)
                if receipts:
                    logger.info(
                        "[CURVE INCLUDED] relay=%s block=%d txHash=%s",
                        relay,
                        target_block,
                        receipts[0].transactionHash.hex(),
                    )
                    return True
                logger.info("Curve router bundle missed via %s block %d", relay, target_block)
            except Exception as exc:
                logger.warning("Curve router bundle wait/receipt error via %s: %s", relay, exc)
            return False

        async def _wait_receipt_poll() -> bool:
            try:
                while self.w3.eth.block_number < target_block and not self.stop.is_set():
                    await asyncio.sleep(0.2)
                deadline = loop.time() + 4.0
                while loop.time() < deadline:
                    for tx_hash in tx_hashes:
                        try:
                            receipt = await loop.run_in_executor(
                                None,
                                self.w3.eth.get_transaction_receipt,
                                tx_hash,
                            )
                            if receipt and int(receipt.get("blockNumber", 0)) == target_block:
                                logger.info(
                                    "[CURVE INCLUDED] receipt poll block=%d txHash=%s",
                                    target_block,
                                    tx_hash,
                                )
                                return True
                        except Exception:
                            pass
                    await asyncio.sleep(0.25)
                logger.info("Curve router bundle missed via receipt poll block %d", target_block)
            except Exception as exc:
                logger.warning("Curve router receipt poll error: %s", exc)
            return False

        waiters = [
            _wait_flashbots_like(item)
            for item in submissions
            if item.get("relay") != "bloXroute"
        ]
        waiters.append(_wait_receipt_poll())
        results = await asyncio.gather(*waiters, return_exceptions=False)
        included = any(results)
        if not included:
            logger.info(
                "Curve router bundle missed block %d on all relays; not retrying stale tx",
                target_block,
            )
        return {
            "included": included,
            "tx_hashes": tx_hashes,
            "bundle_hashes": bundle_hashes,
            "bloxroute_bundle_hashes": [
                str(item.get("bundle_hash", ""))
                for item in submissions
                if item and item.get("relay") == "bloXroute" and item.get("bundle_hash")
            ],
            "submissions": submissions,
        }

    def _save_bundle_diagnostic_file(
        self,
        signed_txs: list[bytes],
        target_block: int,
        label: str,
        candidates: list[ReadyCandidate],
        submit_result: dict,
    ) -> str:
        os.makedirs(self._diagnostics_dir, exist_ok=True)
        tx_hashes = submit_result.get("tx_hashes") or [Web3.keccak(tx).hex() for tx in signed_txs]
        safe_label = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in label)
        path = os.path.join(
            self._diagnostics_dir,
            f"curve_bundle_{target_block}_{tx_hashes[0]}_{safe_label}.json",
        )
        payload = {
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "target_block": target_block,
            "label": label,
            "tx_hashes": tx_hashes,
            "raw_txs": [tx.hex() for tx in signed_txs],
            "bundle_hashes": submit_result.get("bundle_hashes", []),
            "bloxroute_bundle_hashes": submit_result.get("bloxroute_bundle_hashes", []),
            "submissions": [
                {
                    "relay": item.get("relay", ""),
                    "elapsed_ms": item.get("elapsed_ms", ""),
                    "bundle_hash": item.get("bundle_hash", ""),
                }
                for item in submit_result.get("submissions", [])
            ],
            "candidates": [
                {
                    "final_quote": c.pair.final_quote_symbol,
                    "opposite_quote": c.pair.opposite_quote_symbol,
                    "route": c.opportunity.route_summary,
                    "net_profit_quote": c.profit.net_profit_quote,
                    "gross_profit_quote": c.profit.gross_profit_quote,
                    "gas_cost_quote": c.profit.gas_cost_quote,
                    "coinbase_bribe_quote": c.profit.coinbase_bribe_quote,
                    "coinbase_bribe_wei": c.profit.coinbase_bribe_wei,
                    "tx_value_wei": int(c.tx.get("value", 0) or 0),
                    "native_value_sum_wei": sum(int(leg.firm_quote.value or 0) for leg in c.profit.legs),
                    "decoded_coinbase_bribe_wei": self._decode_coinbase_bribe_wei(
                        str(c.tx.get("data", ""))
                    ),
                    "tx": self._jsonify_tx(c.tx),
                }
                for c in candidates
            ],
        }
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
            logger.info("[CURVE RAW TX SAVED] path=%s", path)
        except Exception as exc:
            logger.warning("[CURVE RAW TX SAVE ERROR] path=%s err=%s", path, exc)
            return ""
        return path

    @staticmethod
    def _jsonify_tx(tx: dict) -> dict:
        out = {}
        for key, value in tx.items():
            if isinstance(value, bytes):
                out[key] = value.hex()
            elif isinstance(value, int):
                out[key] = value
            else:
                out[key] = str(value)
        return out

    def _decode_coinbase_bribe_wei(self, calldata: str) -> Optional[int]:
        if self.executor is None or not calldata:
            return None
        try:
            _, decoded = self.executor._contract.decode_function_input(calldata)  # noqa: SLF001
            params = decoded.get("p") if isinstance(decoded, dict) else None
            if isinstance(params, dict):
                return int(params.get("coinbaseBribeWei", 0) or 0)
            if isinstance(params, (tuple, list)):
                return int(params[-1] or 0)
        except Exception as exc:
            logger.warning("[CURVE BRIBE DECODE ERROR] %s", exc)
        return None

    def _start_background_task(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)

        def _done(done: asyncio.Task) -> None:
            self._background_tasks.discard(done)
            try:
                exc = done.exception()
            except asyncio.CancelledError:
                return
            if exc:
                logger.warning("[CURVE BACKGROUND TASK ERROR] %s", exc)

        task.add_done_callback(_done)

    async def _diagnose_missed_bundle(
        self,
        signed_txs: list[bytes],
        target_block: int,
        label: str,
        expected_coinbase_bribe_wei: int = 0,
        txs: Optional[list[dict]] = None,
        bundle_hashes: Optional[list[str]] = None,
        bloxroute_bundle_hashes: Optional[list[str]] = None,
        raw_tx_path: str = "",
    ) -> None:
        if self.fb is None:
            return
        for bundle_hash in dict.fromkeys(bloxroute_bundle_hashes or []):
            if not bundle_hash:
                continue
            self._start_background_task(
                self._diagnose_bloxroute_bundle_trace(
                    bundle_hash,
                    target_block,
                    label,
                    raw_tx_path,
                )
            )
        for bundle_hash in dict.fromkeys(bundle_hashes or []):
            if not bundle_hash:
                continue
            try:
                stats = await asyncio.wait_for(
                    self.fb.get_bundle_stats_v2_async(bundle_hash, target_block),
                    timeout=6.0,
                )
                logger.info(
                    "[CURVE BUNDLE STATS V2] label=%s target=%d bundleHash=%s stats=%s rawTxPath=%s",
                    label,
                    target_block,
                    bundle_hash,
                    self._compact_json(stats),
                    raw_tx_path,
                )
            except Exception as exc:
                logger.warning(
                    "[CURVE BUNDLE STATS V2 ERROR] label=%s target=%d bundleHash=%s err=%s",
                    label,
                    target_block,
                    bundle_hash,
                    exc,
                )
        await self._diagnose_conflicting_bundle(signed_txs, target_block, label)
        for sim_block in (target_block - 1, target_block, target_block + 1):
            sim_ok = False
            try:
                while self.w3.eth.block_number < sim_block and not self.stop.is_set():
                    await asyncio.sleep(0.2)
                started = time.time()
                sim = await asyncio.wait_for(
                    self.fb.simulate_bundle_async(signed_txs, target_block=sim_block),
                    timeout=8.0,
                )
                sim_ok = True
                logger.info(
                    "[CURVE MISSED DIAG OK] label=%s originalTarget=%d simBlock=%d "
                    "relay=%s gasUsed=%s expectedCoinbaseBribeWei=%d coinbaseDiff=%s "
                    "gasFees=%s ethSentToCoinbase=%s elapsed=%.0fms rawTxPath=%s",
                    label,
                    target_block,
                    sim_block,
                    sim.get("_relay", ""),
                    int(sim.get("totalGasUsed") or 0),
                    expected_coinbase_bribe_wei,
                    sim.get("coinbaseDiff", ""),
                    sim.get("gasFees", ""),
                    sim.get("ethSentToCoinbase", ""),
                    (time.time() - started) * 1000,
                    raw_tx_path,
                )
            except Exception as exc:
                logger.warning(
                    "[CURVE MISSED DIAG ERROR] label=%s originalTarget=%d simBlock=%d err=%s",
                    label,
                    target_block,
                    sim_block,
                    exc,
                )
            if txs:
                await self._trace_coinbase_payment(
                    txs[0],
                    sim_block,
                    label,
                    expected_coinbase_bribe_wei,
                    sim_ok=sim_ok,
                )

    async def _diagnose_conflicting_bundle(
        self,
        signed_txs: list[bytes],
        target_block: int,
        label: str,
    ) -> None:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self._get_conflicting_bundle_diagnostic,
                    signed_txs,
                    target_block,
                ),
                timeout=12.0,
            )
            logger.info(
                "[CURVE CONFLICTING BUNDLE] label=%s target=%d result=%s",
                label,
                target_block,
                self._compact_json(result),
            )
        except Exception as exc:
            logger.warning(
                "[CURVE CONFLICTING BUNDLE ERROR] label=%s target=%d err=%s",
                label,
                target_block,
                exc,
            )

    async def _diagnose_bloxroute_bundle_trace(
        self,
        bundle_hash: str,
        target_block: int,
        label: str,
        raw_tx_path: str,
    ) -> None:
        if self.fb is None:
            return
        if self._bloxroute_trace_count >= self.args.bloxroute_trace_max_per_run:
            logger.info(
                "[CURVE BLOXROUTE TRACE SKIP] label=%s target=%d bundleHash=%s reason=max_per_run",
                label,
                target_block,
                bundle_hash,
            )
            return
        self._bloxroute_trace_count += 1
        delay = max(0.0, self.args.bloxroute_trace_delay_seconds)
        if delay:
            await asyncio.sleep(delay)
        try:
            trace = await asyncio.wait_for(
                self.fb.get_bloxroute_eth_bundle_trace_async(bundle_hash, target_block),
                timeout=10.0,
            )
            logger.info(
                "[CURVE BLOXROUTE TRACE] label=%s target=%d bundleHash=%s trace=%s rawTxPath=%s",
                label,
                target_block,
                bundle_hash,
                self._compact_json(trace),
                raw_tx_path,
            )
        except Exception as exc:
            logger.warning(
                "[CURVE BLOXROUTE TRACE ERROR] label=%s target=%d bundleHash=%s err=%s",
                label,
                target_block,
                bundle_hash,
                exc,
            )

    def _get_conflicting_bundle_diagnostic(
        self,
        signed_txs: list[bytes],
        target_block: int,
    ) -> dict:
        assert self.fb is not None
        base_fee = int(self.w3.eth.get_block(target_block).get("baseFeePerGas", 0) or 0)
        initial = self.fb.call_bundle_diagnostic(
            signed_txs,
            target_block,
            state_block=target_block - 1,
        )
        target_results = initial.get("results") or []
        target_pricing = self._calculate_bundle_pricing(target_results, base_fee)
        blocks_api = self._fetch_flashbots_blocks_api(target_block)
        block_details = (blocks_api.get("blocks") or [None])[0]
        if not block_details:
            return {
                "conflictType": "NoBundlesInBlock",
                "targetBundleGasPricing": target_pricing,
                "blocksApiLatest": blocks_api.get("latest_block_number"),
            }
        txs = block_details.get("transactions") or []
        if not txs:
            return {
                "conflictType": "NoBundlesInBlock",
                "targetBundleGasPricing": target_pricing,
                "blocksApiLatest": blocks_api.get("latest_block_number"),
            }

        bundle_ids = sorted({int(tx.get("bundle_index", 0) or 0) for tx in txs})
        signed_prior: list[bytes] = []
        for bundle_id in bundle_ids[:8]:
            current = [tx for tx in txs if int(tx.get("bundle_index", 0) or 0) == bundle_id]
            competitor_pricing = self._calculate_bundle_pricing(current, base_fee)
            try:
                for tx in current:
                    signed_prior.append(self._fetch_raw_transaction(tx.get("transaction_hash", "")))
            except Exception as exc:
                return {
                    "conflictType": "RawTxUnavailable",
                    "rawError": str(exc),
                    "targetBundleGasPricing": target_pricing,
                    "conflictingBundleGasPricing": competitor_pricing,
                    "conflictingBundleIndex": bundle_id,
                    "conflictingTxCount": len(current),
                    "blocksApiLatest": blocks_api.get("latest_block_number"),
                }

            combined = self.fb.call_bundle_diagnostic(
                [*signed_prior, *signed_txs],
                target_block,
                state_block=target_block - 1,
            )
            combined_results = combined.get("results") or []
            target_slice = combined_results[-len(signed_txs):] if signed_txs else []
            conflict = self._compare_target_simulation(target_results, target_slice)
            if conflict != "NoConflict":
                return {
                    "conflictType": conflict,
                    "targetBundleGasPricing": target_pricing,
                    "conflictingBundleGasPricing": competitor_pricing,
                    "conflictingBundleIndex": bundle_id,
                    "conflictingTxCount": len(current),
                    "blocksApiLatest": blocks_api.get("latest_block_number"),
                }

        return {
            "conflictType": "NoConflict",
            "targetBundleGasPricing": target_pricing,
            "checkedBundleCount": min(len(bundle_ids), 8),
            "blocksApiLatest": blocks_api.get("latest_block_number"),
        }

    def _fetch_flashbots_blocks_api(self, target_block: int) -> dict:
        url = f"https://blocks.flashbots.net/v1/blocks?block_number={target_block}"
        with urllib.request.urlopen(url, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _fetch_raw_transaction(self, tx_hash: str) -> bytes:
        if not tx_hash:
            raise ValueError("missing transaction_hash")
        response = self.w3.provider.make_request("eth_getRawTransactionByHash", [tx_hash])
        if response.get("error"):
            raise RuntimeError(response["error"])
        raw = response.get("result")
        if not raw:
            raise RuntimeError(f"raw tx unavailable for {tx_hash}")
        raw = raw[2:] if raw.startswith("0x") else raw
        return bytes.fromhex(raw)

    def _compare_target_simulation(self, initial: list[dict], target: list[dict]) -> str:
        if len(initial) != len(target):
            return "Error"
        for before, after in zip(initial, target):
            if ("error" in before) != ("error" in after):
                return "Error"
            if self._parse_int(after.get("ethSentToCoinbase", 0)) != self._parse_int(
                before.get("ethSentToCoinbase", 0)
            ):
                return "CoinbasePayment"
            if self._parse_int(after.get("gasUsed", 0)) != self._parse_int(before.get("gasUsed", 0)):
                return "GasUsed"
        return "NoConflict"

    def _calculate_bundle_pricing(self, tx_results: list[dict], base_fee: int) -> dict:
        gas_used_total = 0
        gas_fees_paid_by_searcher = 0
        priority_fees_received_by_miner = 0
        eth_sent_to_coinbase = 0
        for tx in tx_results:
            gas_used = self._parse_int(tx.get("gas_used", tx.get("gasUsed", 0)))
            eth_sent = self._parse_int(
                tx.get("coinbase_transfer", tx.get("ethSentToCoinbase", 0))
            )
            total_miner_reward = self._parse_int(
                tx.get("total_miner_reward", tx.get("coinbaseDiff", 0))
            )
            priority_fee = max(0, total_miner_reward - eth_sent)
            gas_used_total += gas_used
            eth_sent_to_coinbase += eth_sent
            priority_fees_received_by_miner += priority_fee
            gas_fees_paid_by_searcher += base_fee * gas_used + priority_fee
        if gas_used_total > 0:
            effective_gas_price = (eth_sent_to_coinbase + gas_fees_paid_by_searcher) // gas_used_total
            effective_priority_fee = (
                eth_sent_to_coinbase + priority_fees_received_by_miner
            ) // gas_used_total
        else:
            effective_gas_price = 0
            effective_priority_fee = 0
        return {
            "txCount": len(tx_results),
            "gasUsed": gas_used_total,
            "gasFeesPaidBySearcher": gas_fees_paid_by_searcher,
            "priorityFeesReceivedByMiner": priority_fees_received_by_miner,
            "ethSentToCoinbase": eth_sent_to_coinbase,
            "effectiveGasPriceToSearcher": effective_gas_price,
            "effectivePriorityFeeToMiner": effective_priority_fee,
        }

    async def _trace_coinbase_payment(
        self,
        tx: dict,
        block_number: int,
        label: str,
        expected_coinbase_bribe_wei: int,
        sim_ok: bool,
    ) -> None:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._debug_trace_coinbase_payment, tx, block_number),
                timeout=8.0,
            )
            logger.info(
                "[CURVE TRACE COINBASE] label=%s block=%d simOk=%s coinbase=%s "
                "expectedWei=%d traceValueWei=%d callCount=%d matched=%s",
                label,
                block_number,
                sim_ok,
                result.get("coinbase", ""),
                expected_coinbase_bribe_wei,
                result.get("value_wei", 0),
                result.get("call_count", 0),
                result.get("value_wei", 0) == expected_coinbase_bribe_wei,
            )
        except Exception as exc:
            logger.warning("[CURVE TRACE COINBASE ERROR] label=%s block=%d err=%s", label, block_number, exc)

    def _debug_trace_coinbase_payment(self, tx: dict, block_number: int) -> dict:
        block = self.w3.eth.get_block(block_number)
        coinbase = (block.get("miner") or block.get("author") or "").lower()
        call_tx = {
            "from": tx.get("from"),
            "to": tx.get("to"),
            "data": tx.get("data", "0x"),
            "value": hex(int(tx.get("value", 0) or 0)),
            "gas": hex(int(tx.get("gas", self.args.tx_gas_limit) or self.args.tx_gas_limit)),
        }
        if tx.get("maxFeePerGas") is not None:
            call_tx["maxFeePerGas"] = hex(int(tx["maxFeePerGas"]))
        if tx.get("maxPriorityFeePerGas") is not None:
            call_tx["maxPriorityFeePerGas"] = hex(int(tx["maxPriorityFeePerGas"]))
        response = self.w3.provider.make_request(
            "debug_traceCall",
            [call_tx, hex(block_number), {"tracer": "callTracer"}],
        )
        if response.get("error"):
            raise RuntimeError(response["error"])
        trace = response.get("result", {})
        value_wei, call_count = self._sum_coinbase_calls(trace, coinbase)
        return {"coinbase": coinbase, "value_wei": value_wei, "call_count": call_count}

    def _sum_coinbase_calls(self, node: dict, coinbase: str) -> tuple[int, int]:
        total = 0
        count = 0
        if not isinstance(node, dict):
            return total, count
        to_addr = str(node.get("to", "")).lower()
        value = self._parse_int(node.get("value", 0))
        if coinbase and to_addr == coinbase and value > 0:
            total += value
            count += 1
        for child in node.get("calls") or []:
            child_total, child_count = self._sum_coinbase_calls(child, coinbase)
            total += child_total
            count += child_count
        return total, count

    @staticmethod
    def _parse_int(value) -> int:
        if value in (None, ""):
            return 0
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            return int(value, 0)
        return int(value)

    @staticmethod
    def _compact_json(value) -> str:
        try:
            return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        except Exception:
            return str(value)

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
                *(uni.refresh_full_state(reason="curve-live-periodic") for uni in self._unique_unis())
            )
            logger.info("[FULL_REFRESH] completed in %.0fms", (time.time() - started) * 1000)
        except Exception as exc:
            logger.warning("[FULL_REFRESH ERROR] %s", exc)

    def _write_row(
        self,
        observed_block: int,
        target_block: int,
        pair: CurvePairContext,
        opp: Optional[CurveRouteOpportunity],
        pr: Optional[CurveRouterProfitResult],
        eth_call_ok: bool,
        gas_estimate: Optional[int],
        sim_ok: bool,
        reason: str,
        started: float,
        submitted: bool = False,
        included: bool = False,
        stale: bool = False,
        submit_ms_until_target: Optional[float] = None,
        tx_hash: str = "",
        bundle_hashes: str = "",
        raw_tx_path: str = "",
        expected_coinbase_bribe_wei: Optional[int] = None,
    ) -> None:
        if self._csv_writer is None:
            return
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "observed_block": observed_block,
            "target_block": target_block,
            "final_quote": pair.final_quote_symbol,
            "opposite_quote": pair.opposite_quote_symbol,
            "route": opp.route_summary if opp else "",
            "leg_count": len(pr.legs) if pr else 0,
            "screen_size_weth": opp.size_weth if opp else "",
            "screen_net_quote": opp.estimated_profit_quote if opp else "",
            "screen_opposite_fraction": opp.opposite_fraction if opp else "",
            "exact_size_weth": pr.size_weth if pr else "",
            "native_final_in": pr.native_amount_in_final_quote if pr else "",
            "native_opposite_in": pr.native_amount_in_opposite_quote if pr else "",
            "same_quote_out": pr.same_quote_out if pr else "",
            "opposite_quote_out": pr.opposite_quote_out if pr else "",
            "same_quote_profit": pr.same_quote_profit if pr else "",
            "opposite_quote_profit": pr.opposite_quote_profit if pr else "",
            "curve_converted_out": pr.curve_converted_out if pr else "",
            "gross_profit_quote": pr.gross_profit_quote if pr else "",
            "gas_cost_quote": pr.gas_cost_quote if pr else "",
            "coinbase_bribe_quote": pr.coinbase_bribe_quote if pr else "",
            "net_profit_quote": pr.net_profit_quote if pr else "",
            "min_profit_quote": pr.min_profit_quote if pr else "",
            "self_funding": _self_funding(pr) if pr else "",
            "eth_call_ok": eth_call_ok,
            "eth_call_gas_estimate": gas_estimate or "",
            "bundle_sim_ok": sim_ok,
            "bundle_sim_gas_used": gas_estimate if sim_ok else "",
            "tx_hash": tx_hash,
            "bundle_hashes": bundle_hashes,
            "raw_tx_path": raw_tx_path,
            "diag_expected_coinbase_bribe_wei": (
                expected_coinbase_bribe_wei
                if expected_coinbase_bribe_wei is not None
                else (pr.coinbase_bribe_wei if pr else "")
            ),
            "submitted": submitted,
            "included": included,
            "stale": stale,
            "reason": reason,
            "submit_ms_until_target": submit_ms_until_target if submit_ms_until_target is not None else "",
            "cycle_ms": (time.time() - started) * 1000,
        }
        self._csv_writer.writerow(row)
        self._csv_file.flush()

    def _ms_until_target(self, observed_block: int) -> float:
        seen = self._block_seen_times.get(observed_block)
        if seen is None:
            return -1.0
        return (seen + self.args.block_seconds - time.time()) * 1000

    def _size_variant_multipliers(self) -> list[float]:
        raw = (self.args.size_variant_multipliers or "").strip()
        if not raw:
            return []
        multipliers: list[float] = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                value = float(part)
            except ValueError:
                logger.warning("[CURVE VARIANT CONFIG] invalid multiplier=%s", part)
                continue
            if value > 0:
                multipliers.append(value)
        return multipliers

    def _unique_natives(self) -> list[NativeRFQClient]:
        by_id = {}
        for pair in self.pairs:
            by_id[id(pair.final_native)] = pair.final_native
            by_id[id(pair.opposite_native)] = pair.opposite_native
        return list(by_id.values())

    def _unique_unis(self) -> list[UniswapV3Monitor]:
        by_id = {}
        for pair in self.pairs:
            by_id[id(pair.same_uni)] = pair.same_uni
            by_id[id(pair.opposite_uni)] = pair.opposite_uni
        return list(by_id.values())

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
        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
        await asyncio.gather(*(native.close() for native in self._unique_natives()), return_exceptions=True)
        if self._csv_file:
            self._csv_file.close()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live monitor for Curve router callback")
    parser.add_argument("--contract", default=os.environ.get("CALLBACK_CURVE_ROUTER_ARBITRAGE_CONTRACT_ADDRESS", ""))
    parser.add_argument("--submit", action="store_true", help="Actually submit bundles. Omit for dry live simulation.")
    parser.add_argument("--final-quote", choices=["USDT", "USDC"])
    parser.add_argument("--pre-block-seconds", type=float, default=6.0)
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--full-refresh-seconds", type=float, default=120.0)
    parser.add_argument("--screen-cost-gas-units", type=int, default=300_000)
    parser.add_argument("--tx-gas-limit", type=int, default=1_100_000)
    parser.add_argument("--priority-fee-gwei", type=float, default=float(PRIORITY_FEE_GWEI))
    parser.add_argument("--min-screen-net-quote", type=float, default=0.0)
    parser.add_argument("--min-submit-net-quote", type=float, default=0.5)
    parser.add_argument("--min-live-profit-quote", type=float, default=0.5)
    parser.add_argument("--direct-submit-min-net-quote", type=float, default=2.0)
    parser.add_argument("--curve-slippage-bps", type=int, default=SLIPPAGE_BPS)
    parser.add_argument("--curve-chunk-size-weth", type=float, default=0.01)
    parser.add_argument("--curve-table-points", type=int, default=96)
    parser.add_argument(
        "--size-variant-multipliers",
        default="",
        help="Comma-separated WETH size multipliers for same-nonce variant submit, e.g. 1,0.8,0.6,0.5.",
    )
    parser.add_argument(
        "--same-nonce-size-variants",
        action="store_true",
        help="Submit Curve route size variants as separate one-tx bundles sharing the same nonce.",
    )
    parser.add_argument("--skip-bundle-sim", action="store_true")
    parser.add_argument("--submit-mode", choices=["best", "bundle-all"], default="best")
    parser.add_argument("--bloxroute-trace-delay-seconds", type=float, default=660.0)
    parser.add_argument("--bloxroute-trace-max-per-run", type=int, default=20)
    parser.add_argument("--csv-path", default="")
    parser.add_argument("--log-label", default="default")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    if not args.contract:
        parser.error("missing --contract or CALLBACK_CURVE_ROUTER_ARBITRAGE_CONTRACT_ADDRESS")
    return args


def main() -> None:
    args = _parse_args()
    raise SystemExit(asyncio.run(CallbackCurveRouterMonitor(args).run()))


if __name__ == "__main__":
    main()
