"""
callback_router_monitor.py - Live-capable monitor for NativeRouterCallbackArb.

This is an independent router/split callback path. It does not modify or depend
on the existing single-pool callback monitor.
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
import urllib.request
import uuid
from dataclasses import dataclass, replace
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
)
from executor.callback_router_executor import CallbackRouterExecutor
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import CallbackRouterDetector, RouterOpportunity
from optimizer.callback_router_profit_calculator import (
    CallbackRouterProfitCalculator,
    RouterProfitResult,
)

logger = logging.getLogger(__name__)

CSV_FIELDS = [
    "timestamp",
    "observed_block",
    "target_block",
    "observed_block_timestamp",
    "target_wall_time",
    "block_seen_delay_ms",
    "wait_to_sample_ms",
    "pair",
    "quote_symbol",
    "route",
    "leg_count",
    "screen_size_weth",
    "screen_net_quote",
    "exact_size_weth",
    "gross_profit_quote",
    "gas_cost_quote",
    "coinbase_bribe_quote",
    "net_profit_quote",
    "min_profit_quote",
    "eth_call_ok",
    "eth_call_gas_estimate",
    "bundle_sim_ok",
    "bundle_sim_gas_used",
    "native_value_sum_wei",
    "coinbase_bribe_wei",
    "decoded_coinbase_bribe_wei",
    "tx_value_wei",
    "diag_expected_coinbase_bribe_wei",
    "diag_coinbase_diff",
    "diag_eth_sent_to_coinbase",
    "diag_gas_fees",
    "trace_coinbase_value_wei",
    "trace_coinbase_call_count",
    "tx_hash",
    "bundle_hashes",
    "raw_tx_path",
    "bundle_stats",
    "submitted",
    "included",
    "stale",
    "reason",
    "submit_ms_until_target",
    "firm_quote_min_ms_until_target",
    "firm_quote_max_ms_until_target",
    "cycle_ms",
]

@dataclass
class RouterPairContext:
    name: str
    quote_symbol: str
    quote_address: str
    quote_decimals: int
    native: NativeRFQClient
    uni: UniswapV3Monitor
    detector: CallbackRouterDetector
    calculator: CallbackRouterProfitCalculator


@dataclass
class ReadyCandidate:
    pair: RouterPairContext
    opportunity: RouterOpportunity
    profit: RouterProfitResult
    tx: dict
    raw_tx: bytes
    tx_value_wei: int
    native_value_sum_wei: int
    decoded_coinbase_bribe_wei: Optional[int]
    eth_call_gas: int
    sim_gas: Optional[int]
    sim_ok: bool
    reason: str
    cycle_ms: float


def _setup_logging(level: str, label: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_router_live_{label}_{stamp}.log"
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
    latest = (
        "logs/callback_router_shadow_latest.log"
        if "shadow" in label.lower()
        else "logs/callback_router_live_latest.log"
    )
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


def _route_summary(opp: Optional[RouterOpportunity]) -> str:
    if opp is None:
        return ""
    return ";".join(
        f"{leg.pool_name}:{leg.size_weth:.8f}:{leg.pct:.2f}"
        for leg in opp.legs
        if leg.size_weth > 0
    )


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


class CallbackRouterMonitor:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        self.fb: Optional[FlashbotsClient] = None
        self.executor: Optional[CallbackRouterExecutor] = None
        self.stop = asyncio.Event()
        self.pairs = self._build_pairs()
        self._last_full_refresh = 0.0
        self._full_refresh_task: Optional[asyncio.Task] = None
        self._block_seen_times: dict[int, float] = {}
        self._block_timestamps: dict[int, float] = {}
        self._block_target_wall_times: dict[int, float] = {}
        self._block_wait_to_sample_seconds: dict[int, float] = {}
        self._background_tasks: set[asyncio.Task] = set()
        self._csv_file = None
        self._csv_writer = None
        self._diagnostics_dir = os.path.join("diagnostics", "router_bundles")
        self._bloxroute_trace_count = 0
        self.stats = {
            "cycles": 0,
            "opps": 0,
            "firm": 0,
            "eth_ok": 0,
            "eth_err": 0,
            "sim_ok": 0,
            "sim_err": 0,
            "submit": 0,
            "included": 0,
            "missed": 0,
            "stale": 0,
        }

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
                    quote_address=cfg["quote_address"],
                    quote_decimals=cfg["quote_decimals"],
                    native=native,
                    uni=uni,
                    detector=CallbackRouterDetector(native, uni),
                    calculator=CallbackRouterProfitCalculator(
                        native,
                        uni,
                        cfg["quote_address"],
                        cfg["quote_decimals"],
                        cfg["quote_symbol"],
                    ),
                )
            )
        return pairs

    async def run(self) -> int:
        self._install_signal_handlers()
        self.fb = FlashbotsClient()
        self.executor = CallbackRouterExecutor(self.fb, Web3.to_checksum_address(self.args.contract))
        os.makedirs("reports", exist_ok=True)
        csv_path = self.args.csv_path or (
            "reports/callback_router_live_"
            + datetime.now().strftime("%Y%m%d_%H%M%S")
            + ".csv"
        )
        self._csv_file = open(csv_path, "a", newline="", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=CSV_FIELDS)
        if self._csv_file.tell() == 0:
            self._csv_writer.writeheader()
            self._csv_file.flush()
        logger.info("=" * 72)
        logger.info("CALLBACK ROUTER LIVE MONITOR")
        logger.info("  wallet           : %s", _wallet_address())
        logger.info("  router contract  : %s", self.args.contract)
        logger.info("  submit           : %s", self.args.submit)
        logger.info("  skipBundleSim    : %s", self.args.skip_bundle_sim)
        logger.info("  preBlockSeconds  : %.2f", self.args.pre_block_seconds)
        logger.info("  screenGas        : %d", self.args.screen_gas_limit)
        logger.info("  screenCostGas    : %d", self.args.screen_cost_gas_units)
        logger.info("  txGasLimit       : %d", self.args.tx_gas_limit)
        logger.info("  minSubmitNet     : %.4f quote", self.args.min_submit_net_quote)
        logger.info("  sizeVariants     : %s", self.args.size_variant_multipliers or "<off>")
        logger.info("  sameNonceVariants: %s", self.args.same_nonce_size_variants)
        logger.info("  csv              : %s", csv_path)
        logger.info("=" * 72)
        os.makedirs(self._diagnostics_dir, exist_ok=True)

        try:
            await self._initialize()
            await self._block_loop()
        finally:
            await self._close()
        return 0

    async def _initialize(self) -> None:
        await asyncio.gather(
            *[
                task
                for pair in self.pairs
                for task in (pair.native.update_orderbook(), pair.uni.initialize())
            ]
        )
        self._last_full_refresh = time.time()
        for pair in self.pairs:
            logger.info(
                "[%s] Pool summary: %s",
                pair.name,
                " | ".join(
                    f"{p['name']}={p['price']:.2f} {pair.quote_symbol}/WETH"
                    for p in pair.uni.pool_summary()
                ),
            )

    async def _block_loop(self) -> None:
        last_block = None
        while not self.stop.is_set():
            block = self.w3.eth.block_number
            if block != last_block:
                last_block = block
                seen_at = time.time()
                self._block_seen_times[block] = seen_at
                try:
                    block_timestamp = float(self.w3.eth.get_block(block).get("timestamp", 0) or 0)
                except Exception as exc:
                    logger.warning(
                        "[BLOCK TIMING] failed to fetch timestamp for #%d: %s; falling back to local seen time",
                        block,
                        exc,
                    )
                    block_timestamp = 0.0
                if block_timestamp > 0:
                    self._block_timestamps[block] = block_timestamp
                    target_wall_time = block_timestamp + self.args.block_seconds
                    seen_delay_ms = (seen_at - block_timestamp) * 1000
                else:
                    target_wall_time = seen_at + self.args.block_seconds
                    seen_delay_ms = 0.0
                self._block_target_wall_times[block] = target_wall_time
                wait = max(0.0, target_wall_time - self.args.pre_block_seconds - time.time())
                self._block_wait_to_sample_seconds[block] = wait
                logger.info(
                    "[BLOCK] #%d seen; waiting %.2fs to sample near next block -%.2fs "
                    "chainTs=%.0f seenDelay=%.0fms",
                    block,
                    wait,
                    self.args.pre_block_seconds,
                    block_timestamp,
                    seen_delay_ms,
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
        await asyncio.gather(*(pair.uni.refresh_light_state() for pair in self.pairs))
        await asyncio.gather(*(pair.native.update_orderbook() for pair in self.pairs))

        price_uni = next((p.uni for p in self.pairs if p.uni.is_ready()), self.pairs[0].uni)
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
                ready.extend(x for x in item if isinstance(x, ReadyCandidate))
            elif isinstance(item, Exception):
                logger.warning("[ROUTER EVAL ERROR] %s", item)

        if self.args.submit and ready:
            await self._submit_ready(ready, observed_block, started)

        logger.info(
            "[STATS] cycles=%d opps=%d firm=%d ethOk=%d ethErr=%d simOk=%d simErr=%d "
            "submit=%d included=%d missed=%d stale=%d",
            self.stats["cycles"],
            self.stats["opps"],
            self.stats["firm"],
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

    def _size_variant_multipliers(self) -> list[float]:
        raw = str(self.args.size_variant_multipliers or "").strip()
        if not raw:
            return []
        multipliers: list[float] = []
        seen: set[float] = set()
        for chunk in raw.replace(";", ",").split(","):
            item = chunk.strip()
            if not item:
                continue
            value = float(item)
            if value <= 0:
                continue
            key = round(value, 8)
            if key in seen:
                continue
            seen.add(key)
            multipliers.append(value)
        return multipliers

    async def _evaluate_pair(
        self,
        pair: RouterPairContext,
        observed_block: int,
        gas_gwei: float,
        eth_quote: float,
        screen_gas_cost: float,
        started: float,
    ) -> Optional[ReadyCandidate] | list[ReadyCandidate]:
        assert self.executor is not None and self.fb is not None
        opp = pair.detector.find_best_candidate(screen_gas_cost, self.args.directions)
        if opp is None:
            self._write_row(observed_block, observed_block + 1, pair, None, None, False, None, False, "", started)
            return None

        logger.info(
            "[ROUTER BEST] pair=%s size=%.4fW screenNet=%.4f %s route=%s",
            pair.name,
            opp.size_weth,
            opp.estimated_profit_quote,
            pair.quote_symbol,
            opp.route_summary,
        )
        if opp.estimated_profit_quote < self.args.min_screen_net_quote:
            self._write_row(observed_block, observed_block + 1, pair, opp, None, False, None, False, "screen_below_threshold", started)
            return None
        if self.args.require_multi_leg and len([leg for leg in opp.legs if leg.size_weth > 0]) < 2:
            self._write_row(observed_block, observed_block + 1, pair, opp, None, False, None, False, "not_multi_leg", started)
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
        pair: RouterPairContext,
        best_opp: RouterOpportunity,
        observed_block: int,
        gas_gwei: float,
        eth_quote: float,
        screen_gas_cost: float,
        started: float,
    ) -> list[ReadyCandidate]:
        multipliers = self._size_variant_multipliers() or [1.0]
        variant_opps: list[tuple[float, RouterOpportunity]] = []
        seen_sizes: set[float] = set()
        for multiplier in multipliers:
            size_weth = round(max(0.000001, best_opp.size_weth * multiplier), 8)
            if size_weth in seen_sizes:
                continue
            seen_sizes.add(size_weth)
            opp = pair.detector.opportunity_for_size(
                best_opp.direction,
                size_weth,
                screen_gas_cost,
            )
            if opp is None:
                logger.info(
                    "[ROUTER VARIANT SKIP] pair=%s multiplier=%.4f size=%.8f reason=no_quote",
                    pair.name,
                    multiplier,
                    size_weth,
                )
                continue
            logger.info(
                "[ROUTER VARIANT] pair=%s multiplier=%.4f size=%.4fW screenNet=%.4f %s route=%s",
                pair.name,
                multiplier,
                opp.size_weth,
                opp.estimated_profit_quote,
                pair.quote_symbol,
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
            if self.args.require_multi_leg and len([leg for leg in opp.legs if leg.size_weth > 0]) < 2:
                self._write_row(
                    observed_block,
                    observed_block + 1,
                    pair,
                    opp,
                    None,
                    False,
                    None,
                    False,
                    f"variant_{multiplier:g}_not_multi_leg",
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
                logger.warning("[ROUTER VARIANT EVAL ERROR] pair=%s err=%s", pair.name, item)
        return ready

    async def _evaluate_opportunity_exact(
        self,
        pair: RouterPairContext,
        opp: RouterOpportunity,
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
                "[ROUTER SKIP] pair=%s refinedNet=%.4f below minSubmit=%.4f",
                pair.name,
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
                reason = f"{reason_prefix}+bundle_sim_ok"
            except Exception as exc:
                self.stats["sim_err"] += 1
                if refined.net_profit_quote < self.args.direct_submit_min_net_quote:
                    logger.warning("[ROUTER SIM ERROR] %s", exc)
                    self._write_row(observed_block, observed_block + 1, pair, opp, refined, True, final_call["gas_estimate"], False, f"sim_error:{exc}", started)
                    return None
                logger.warning(
                    "[ROUTER SIM ERROR FALLBACK DIRECT] pair=%s net=%.4f err=%s",
                    pair.name,
                    refined.net_profit_quote,
                    exc,
                )
                reason = f"{reason_prefix}+sim_error_direct_fallback"

        self._write_row(observed_block, observed_block + 1, pair, opp, refined, True, sim_gas or final_call["gas_estimate"], sim_ok, reason, started)
        return ReadyCandidate(
            pair=pair,
            opportunity=opp,
            profit=refined,
            tx=tx,
            raw_tx=raw_tx,
            tx_value_wei=int(tx.get("value", 0) or 0),
            native_value_sum_wei=sum(int(leg.firm_quote.value or 0) for leg in refined.legs),
            decoded_coinbase_bribe_wei=self._decode_coinbase_bribe_wei(tx.get("data", "")),
            eth_call_gas=final_call["gas_estimate"] or 0,
            sim_gas=sim_gas,
            sim_ok=sim_ok,
            reason=reason,
            cycle_ms=(time.time() - started) * 1000,
        )

    async def _eth_call_profit(self, pr: RouterProfitResult, log_context: str = "") -> Optional[dict]:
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
                "[ROUTER ETH_CALL OK%s] legs=%d gas=%s elapsed=%.0fms net=%.4f minProfit=%.4f",
                log_context,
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
            logger.warning("[ROUTER ETH_CALL ERROR%s] %s", log_context, exc)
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
                "[ROUTER SUBMIT STALE] observed=%d current=%d target=%d candidates=%d",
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
        signed_by_candidate = self._sign_ready_candidates(selected, first_nonce, gas_params)

        ms_until = self._ms_until_target(observed_block)
        replacement_uuid = (
            str(uuid.uuid4()) if self.args.second_firm_quote_seconds > 0 else None
        )
        if self.args.submit_mode == "bundle-all" and len(selected) > 1:
            logger.warning(
                "[ROUTER SUBMIT A] bundle-all selected=%d target=%d msUntilTarget=%.0f "
                "replacementUuid=%s",
                len(selected),
                target_block,
                ms_until,
                replacement_uuid or "",
            )
            signed = [raw_tx for _, raw_tx in signed_by_candidate]
            self.stats["submit"] += 1
            result = await self._submit_router_bundle_once(
                signed,
                target_block,
                replacement_uuid=replacement_uuid,
            )
            active_candidates = [candidate for candidate, _ in signed_by_candidate]
            active_signed = signed
            active_result = result
            active_stage = "pre10"
            replaced = await self._maybe_replace_with_second_firm_quote(
                active_candidates,
                observed_block,
                started,
                first_nonce,
                gas_params,
                active_result,
                replacement_uuid,
            )
            if replaced is not None:
                self.stats["submit"] += 1
                active_candidates, active_signed, active_result = replaced
                active_stage = "pre3"
            result = await self._wait_router_bundle_result(
                active_signed,
                target_block,
                active_result,
            )
            included = bool(result["included"])
            self.stats["included" if included else "missed"] += 1
            raw_path = self._save_bundle_diagnostic_file(
                active_signed,
                target_block,
                f"bundle_all_{active_stage}",
                active_candidates,
                result,
            )
            if not included:
                self._start_background_task(
                    self._diagnose_missed_bundle(
                        active_signed,
                        target_block,
                        f"bundle_all:{len(selected)}tx",
                        expected_coinbase_bribe_wei=sum(c.profit.coinbase_bribe_wei for c in active_candidates),
                        txs=[c.tx for c in active_candidates],
                        bundle_hashes=result["bundle_hashes"],
                        bloxroute_bundle_hashes=result.get("bloxroute_bundle_hashes", []),
                        raw_tx_path=raw_path,
                    )
                )
            for candidate in active_candidates:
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
                    tx_value_wei=candidate.tx_value_wei,
                    native_value_sum_wei=candidate.native_value_sum_wei,
                    expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                    decoded_coinbase_bribe_wei=candidate.decoded_coinbase_bribe_wei,
                    tx_hash=",".join(result["tx_hashes"]),
                    bundle_hashes=",".join(result["bundle_hashes"]),
                    raw_tx_path=raw_path,
                )
            return

        candidate, raw_tx = signed_by_candidate[0]
        logger.warning(
            "[ROUTER SUBMIT A] pair=%s target=%d msUntilTarget=%.0f net=%.4f %s "
            "route=%s reason=%s txValueWei=%d nativeValueSumWei=%d coinbaseBribeWei=%d "
            "decodedCoinbaseBribeWei=%s replacementUuid=%s",
            candidate.pair.name,
            target_block,
            ms_until,
            candidate.profit.net_profit_quote,
            candidate.pair.quote_symbol,
            candidate.opportunity.route_summary,
            candidate.reason,
            candidate.tx_value_wei,
            candidate.native_value_sum_wei,
            candidate.profit.coinbase_bribe_wei,
            candidate.decoded_coinbase_bribe_wei,
            replacement_uuid or "",
        )
        expected_value = candidate.native_value_sum_wei + candidate.profit.coinbase_bribe_wei
        if (
            candidate.tx_value_wei != expected_value
            or candidate.decoded_coinbase_bribe_wei != candidate.profit.coinbase_bribe_wei
        ):
            logger.warning(
                "[ROUTER BRIBE VALUE MISMATCH] txValueWei=%d expectedValueWei=%d "
                "nativeValueSumWei=%d coinbaseBribeWei=%d decodedCoinbaseBribeWei=%s",
                candidate.tx_value_wei,
                expected_value,
                candidate.native_value_sum_wei,
                candidate.profit.coinbase_bribe_wei,
                candidate.decoded_coinbase_bribe_wei,
            )
        self.stats["submit"] += 1
        active_candidates = [candidate]
        active_signed = [raw_tx]
        active_result = await self._submit_router_bundle_once(
            active_signed,
            target_block,
            replacement_uuid=replacement_uuid,
        )
        active_stage = "pre10"
        replaced = await self._maybe_replace_with_second_firm_quote(
            active_candidates,
            observed_block,
            started,
            first_nonce,
            gas_params,
            active_result,
            replacement_uuid,
        )
        if replaced is not None:
            self.stats["submit"] += 1
            active_candidates, active_signed, active_result = replaced
            active_stage = "pre3"

        result = await self._wait_router_bundle_result(
            active_signed,
            target_block,
            active_result,
        )
        included = bool(result["included"])
        self.stats["included" if included else "missed"] += 1
        raw_path = self._save_bundle_diagnostic_file(
            active_signed,
            target_block,
            f"{active_candidates[0].pair.name}_{active_stage}",
            active_candidates,
            result,
        )
        if not included:
            tx_hash = Web3.keccak(active_signed[0]).hex()
            self._start_background_task(
                self._diagnose_missed_bundle(
                    active_signed,
                    target_block,
                    f"{active_candidates[0].pair.name}:{tx_hash}",
                    expected_coinbase_bribe_wei=active_candidates[0].profit.coinbase_bribe_wei,
                    txs=[active_candidates[0].tx],
                    bundle_hashes=result["bundle_hashes"],
                    bloxroute_bundle_hashes=result.get("bloxroute_bundle_hashes", []),
                    raw_tx_path=raw_path,
                )
            )
        candidate = active_candidates[0]
        self._write_row(
            observed_block,
            target_block,
            candidate.pair,
            candidate.opportunity,
            candidate.profit,
            True,
            candidate.sim_gas or candidate.eth_call_gas,
            candidate.sim_ok,
            f"submit_result_{active_stage}",
            started,
            submitted=True,
            included=included,
            submit_ms_until_target=ms_until,
            tx_value_wei=candidate.tx_value_wei,
            native_value_sum_wei=candidate.native_value_sum_wei,
            expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
            decoded_coinbase_bribe_wei=candidate.decoded_coinbase_bribe_wei,
            tx_hash=",".join(result["tx_hashes"]),
            bundle_hashes=",".join(result["bundle_hashes"]),
            raw_tx_path=raw_path,
        )

    async def _submit_same_nonce_size_variants(
        self,
        ready: list[ReadyCandidate],
        observed_block: int,
        started: float,
    ) -> None:
        assert self.fb is not None
        target_block = observed_block + 1
        best = max(ready, key=lambda c: c.profit.net_profit_quote)
        selected = [
            candidate
            for candidate in ready
            if candidate.pair.name == best.pair.name
            and candidate.opportunity.direction == best.opportunity.direction
        ]
        selected = sorted(selected, key=lambda c: c.profit.size_weth, reverse=True)
        max_variants = len(self._size_variant_multipliers()) or len(selected)
        selected = selected[:max_variants]
        if not selected:
            return

        gas_params = self.fb.get_gas_params(self.args.priority_fee_gwei)
        first_nonce = self.fb.w3.eth.get_transaction_count(self.fb.account.address, "pending")
        signed_by_candidate = self._sign_ready_candidates(
            selected,
            first_nonce,
            gas_params,
            same_nonce=True,
        )
        ms_until = self._ms_until_target(observed_block)
        logger.warning(
            "[ROUTER SAME NONCE VARIANTS SUBMIT] pair=%s target=%d nonce=%d variants=%d "
            "msUntilTarget=%.0f sizes=%s nets=%s",
            best.pair.name,
            target_block,
            first_nonce,
            len(signed_by_candidate),
            ms_until,
            ",".join(f"{c.profit.size_weth:.6f}W" for c, _ in signed_by_candidate),
            ",".join(f"{c.profit.net_profit_quote:.4f}" for c, _ in signed_by_candidate),
        )
        for candidate, _ in signed_by_candidate:
            expected_value = candidate.native_value_sum_wei + candidate.profit.coinbase_bribe_wei
            if (
                candidate.tx_value_wei != expected_value
                or candidate.decoded_coinbase_bribe_wei != candidate.profit.coinbase_bribe_wei
            ):
                logger.warning(
                    "[ROUTER VARIANT BRIBE VALUE MISMATCH] pair=%s size=%.6f txValueWei=%d "
                    "expectedValueWei=%d nativeValueSumWei=%d coinbaseBribeWei=%d "
                    "decodedCoinbaseBribeWei=%s",
                    candidate.pair.name,
                    candidate.profit.size_weth,
                    candidate.tx_value_wei,
                    expected_value,
                    candidate.native_value_sum_wei,
                    candidate.profit.coinbase_bribe_wei,
                    candidate.decoded_coinbase_bribe_wei,
                )

        submit_inputs = [(candidate, raw_tx) for candidate, raw_tx in signed_by_candidate]
        self.stats["submit"] += len(submit_inputs)
        submit_results_raw = await asyncio.gather(
            *[
                self._submit_router_bundle_once([raw_tx], target_block, replacement_uuid=None)
                for _, raw_tx in submit_inputs
            ],
            return_exceptions=True,
        )
        submit_results: list[dict] = []
        for (candidate, raw_tx), item in zip(submit_inputs, submit_results_raw):
            tx_hash = Web3.keccak(raw_tx).hex()
            if isinstance(item, Exception):
                logger.warning(
                    "[ROUTER VARIANT SUBMIT ERROR] pair=%s size=%.6f txHash=%s err=%s",
                    candidate.pair.name,
                    candidate.profit.size_weth,
                    tx_hash,
                    item,
                )
                submit_results.append(
                    {
                        "included": False,
                        "tx_hashes": [tx_hash],
                        "bundle_hashes": [],
                        "bloxroute_bundle_hashes": [],
                        "submissions": [],
                    }
                )
            else:
                submit_results.append(item)

        wait_results = await asyncio.gather(
            *[
                self._wait_router_bundle_result([raw_tx], target_block, submit_result)
                for (_, raw_tx), submit_result in zip(submit_inputs, submit_results)
            ],
            return_exceptions=True,
        )
        normalized_results: list[dict] = []
        for (candidate, raw_tx), submit_result, item in zip(submit_inputs, submit_results, wait_results):
            if isinstance(item, Exception):
                logger.warning(
                    "[ROUTER VARIANT WAIT ERROR] pair=%s size=%.6f txHash=%s err=%s",
                    candidate.pair.name,
                    candidate.profit.size_weth,
                    Web3.keccak(raw_tx).hex(),
                    item,
                )
                normalized_results.append({**submit_result, "included": False})
            else:
                normalized_results.append(item)

        included_any = any(bool(result.get("included")) for result in normalized_results)
        self.stats["included" if included_any else "missed"] += 1
        all_signed = [raw_tx for _, raw_tx in submit_inputs]
        all_candidates = [candidate for candidate, _ in submit_inputs]
        combined_result = {
            "included": included_any,
            "tx_hashes": [Web3.keccak(raw_tx).hex() for raw_tx in all_signed],
            "bundle_hashes": list(
                dict.fromkeys(
                    bundle_hash
                    for result in normalized_results
                    for bundle_hash in result.get("bundle_hashes", [])
                    if bundle_hash
                )
            ),
            "bloxroute_bundle_hashes": list(
                dict.fromkeys(
                    bundle_hash
                    for result in normalized_results
                    for bundle_hash in result.get("bloxroute_bundle_hashes", [])
                    if bundle_hash
                )
            ),
            "submissions": [
                submission
                for result in normalized_results
                for submission in result.get("submissions", [])
            ],
        }
        raw_path = self._save_bundle_diagnostic_file(
            all_signed,
            target_block,
            f"same_nonce_size_variants_{best.pair.name}",
            all_candidates,
            combined_result,
        )

        for candidate, raw_tx, result in zip(all_candidates, all_signed, normalized_results):
            candidate_included = bool(result.get("included"))
            if not candidate_included:
                tx_hash = Web3.keccak(raw_tx).hex()
                self._start_background_task(
                    self._diagnose_missed_bundle(
                        [raw_tx],
                        target_block,
                        f"size_variant:{candidate.pair.name}:{candidate.profit.size_weth:.6f}W:{tx_hash}",
                        expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                        txs=[candidate.tx],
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
                "same_nonce_size_variant_submit_result",
                started,
                submitted=True,
                included=candidate_included,
                submit_ms_until_target=ms_until,
                tx_value_wei=candidate.tx_value_wei,
                native_value_sum_wei=candidate.native_value_sum_wei,
                expected_coinbase_bribe_wei=candidate.profit.coinbase_bribe_wei,
                decoded_coinbase_bribe_wei=candidate.decoded_coinbase_bribe_wei,
                tx_hash=",".join(result.get("tx_hashes", [])),
                bundle_hashes=",".join(result.get("bundle_hashes", [])),
                raw_tx_path=raw_path,
            )

    def _sign_ready_candidates(
        self,
        candidates: list[ReadyCandidate],
        first_nonce: int,
        gas_params: dict,
        same_nonce: bool = False,
    ) -> list[tuple[ReadyCandidate, bytes]]:
        assert self.executor is not None and self.fb is not None
        signed: list[tuple[ReadyCandidate, bytes]] = []
        for offset, candidate in enumerate(candidates):
            tx = self.executor.build_tx(
                candidate.profit,
                nonce=first_nonce if same_nonce else first_nonce + offset,
                gas_params=gas_params,
                gas_limit=self.args.tx_gas_limit,
            )
            raw_tx = self.fb.sign_transaction(tx)
            signed.append(
                (
                    replace(
                        candidate,
                        tx=tx,
                        raw_tx=raw_tx,
                        tx_value_wei=int(tx.get("value", 0) or 0),
                        native_value_sum_wei=sum(
                            int(leg.firm_quote.value or 0)
                            for leg in candidate.profit.legs
                        ),
                        decoded_coinbase_bribe_wei=self._decode_coinbase_bribe_wei(
                            tx.get("data", "")
                        ),
                    ),
                    raw_tx,
                )
            )
        return signed

    async def _maybe_replace_with_second_firm_quote(
        self,
        active_candidates: list[ReadyCandidate],
        observed_block: int,
        started: float,
        first_nonce: int,
        gas_params: dict,
        first_submit_result: dict,
        replacement_uuid: Optional[str],
    ) -> Optional[tuple[list[ReadyCandidate], list[bytes], dict]]:
        if not active_candidates or self.args.second_firm_quote_seconds <= 0:
            return None
        target_block = observed_block + 1
        refreshed = await self._maybe_second_firm_quote_refresh(
            active_candidates,
            observed_block,
            started,
        )
        old_net = sum(c.profit.net_profit_quote for c in active_candidates)
        new_net = sum(c.profit.net_profit_quote for c in refreshed)
        if new_net <= old_net:
            logger.info(
                "[ROUTER SECOND FIRM KEEP A] target=%d oldNet=%.4f newNet=%.4f",
                target_block,
                old_net,
                new_net,
            )
            return None
        if self.w3.eth.block_number >= target_block:
            logger.warning(
                "[ROUTER SECOND FIRM REPLACE STALE] observed=%d current=%d target=%d "
                "oldNet=%.4f newNet=%.4f",
                observed_block,
                self.w3.eth.block_number,
                target_block,
                old_net,
                new_net,
            )
            return None

        logger.warning(
            "[ROUTER SECOND FIRM REPLACE B] target=%d oldNet=%.4f newNet=%.4f "
            "replacementUuid=%s oldBundleHashes=%s",
            target_block,
            old_net,
            new_net,
            replacement_uuid or "",
            ",".join(first_submit_result.get("bundle_hashes", [])),
        )
        if replacement_uuid:
            cancel_results = await self.fb.cancel_bundle_all_async(replacement_uuid)
            logger.info(
                "[ROUTER SECOND FIRM CANCEL A] target=%d replacementUuid=%s results=%s",
                target_block,
                replacement_uuid,
                self._compact_json(cancel_results),
            )
        signed_by_candidate = self._sign_ready_candidates(refreshed, first_nonce, gas_params)
        signed = [raw_tx for _, raw_tx in signed_by_candidate]
        result = await self._submit_router_bundle_once(
            signed,
            target_block,
            replacement_uuid=replacement_uuid,
        )
        return [candidate for candidate, _ in signed_by_candidate], signed, result

    async def _maybe_second_firm_quote_refresh(
        self,
        ready: list[ReadyCandidate],
        observed_block: int,
        started: float,
    ) -> list[ReadyCandidate]:
        if not ready or self.args.second_firm_quote_seconds <= 0:
            return ready
        target_wall_time = self._target_wall_time(observed_block)
        if target_wall_time is None:
            return ready
        refresh_at = target_wall_time - self.args.second_firm_quote_seconds
        wait_seconds = refresh_at - time.time()
        if wait_seconds > 0:
            logger.info(
                "[ROUTER SECOND FIRM WAIT] observed=%d wait=%.0fms before target -%.2fs",
                observed_block,
                wait_seconds * 1000,
                self.args.second_firm_quote_seconds,
            )
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=wait_seconds)
                return ready
            except asyncio.TimeoutError:
                pass

        target_block = observed_block + 1
        if self.w3.eth.block_number >= target_block:
            logger.warning(
                "[ROUTER SECOND FIRM SKIP] observed=%d current=%d target=%d reason=stale",
                observed_block,
                self.w3.eth.block_number,
                target_block,
            )
            return ready

        price_uni = next((p.uni for p in self.pairs if p.uni.is_ready()), self.pairs[0].uni)
        try:
            gas_gwei, eth_quote = _gas_and_eth_price(
                self.w3,
                price_uni,
                self.args.priority_fee_gwei,
            )
        except Exception as exc:
            logger.warning("[ROUTER SECOND FIRM GAS ERROR] %s", exc)
            return ready

        refreshed = await asyncio.gather(
            *[
                self._refresh_candidate_firm_quote(candidate, gas_gwei, eth_quote, started)
                for candidate in ready
            ],
            return_exceptions=True,
        )
        output: list[ReadyCandidate] = []
        for original, item in zip(ready, refreshed):
            if isinstance(item, ReadyCandidate):
                output.append(item)
            else:
                if isinstance(item, Exception):
                    logger.warning(
                        "[ROUTER SECOND FIRM ERROR] pair=%s err=%s",
                        original.pair.name,
                        item,
                    )
                output.append(original)
        return output

    async def _refresh_candidate_firm_quote(
        self,
        candidate: ReadyCandidate,
        gas_gwei: float,
        eth_quote: float,
        started: float,
    ) -> ReadyCandidate:
        assert self.executor is not None
        pair = candidate.pair
        try:
            await pair.native.update_orderbook()
            refreshed = await pair.calculator.evaluate(
                candidate.opportunity,
                Web3.to_checksum_address(self.args.contract),
                gas_gwei,
                eth_quote,
                gas_units=candidate.eth_call_gas or self.args.screen_cost_gas_units,
                min_live_profit_quote=self.args.min_live_profit_quote,
            )
        except Exception as exc:
            logger.warning("[ROUTER SECOND FIRM FAILED] pair=%s err=%s", pair.name, exc)
            return candidate

        if refreshed is None:
            logger.info("[ROUTER SECOND FIRM KEEP] pair=%s reason=no_refreshed_quote", pair.name)
            return candidate
        self.stats["firm"] += 1

        eth_call = await self._eth_call_profit(refreshed)
        if eth_call is None:
            self.stats["eth_err"] += 1
            logger.info("[ROUTER SECOND FIRM KEEP] pair=%s reason=eth_call_failed", pair.name)
            return candidate
        self.stats["eth_ok"] += 1

        refined = pair.calculator.reprice_existing(
            refreshed,
            gas_gwei,
            eth_quote,
            eth_call["gas_estimate"] or candidate.eth_call_gas or self.args.tx_gas_limit,
            self.args.min_live_profit_quote,
        )
        final_call = await self._eth_call_profit(refined)
        if final_call is None:
            self.stats["eth_err"] += 1
            logger.info("[ROUTER SECOND FIRM KEEP] pair=%s reason=final_eth_call_failed", pair.name)
            return candidate
        self.stats["eth_ok"] += 1

        old_net = candidate.profit.net_profit_quote
        new_net = refined.net_profit_quote
        if new_net <= old_net:
            logger.info(
                "[ROUTER SECOND FIRM KEEP] pair=%s oldNet=%.4f newNet=%.4f",
                pair.name,
                old_net,
                new_net,
            )
            return candidate

        tx = self.executor.build_tx(
            refined,
            gas_params=self.fb.get_gas_params(self.args.priority_fee_gwei) if self.fb else None,
            gas_limit=self.args.tx_gas_limit,
        )
        logger.info(
            "[ROUTER SECOND FIRM USE] pair=%s oldNet=%.4f newNet=%.4f oldBribeWei=%d newBribeWei=%d",
            pair.name,
            old_net,
            new_net,
            candidate.profit.coinbase_bribe_wei,
            refined.coinbase_bribe_wei,
        )
        return replace(
            candidate,
            profit=refined,
            tx=tx,
            raw_tx=b"",
            tx_value_wei=int(tx.get("value", 0) or 0),
            native_value_sum_wei=sum(int(leg.firm_quote.value or 0) for leg in refined.legs),
            decoded_coinbase_bribe_wei=self._decode_coinbase_bribe_wei(tx.get("data", "")),
            eth_call_gas=final_call["gas_estimate"] or 0,
            reason=f"{candidate.reason}+second_firm_quote",
            cycle_ms=(time.time() - started) * 1000,
        )

    async def _send_router_bundle_once_and_wait(
        self,
        signed_txs: list[bytes],
        target_block: int,
    ) -> dict:
        submit_result = await self._submit_router_bundle_once(signed_txs, target_block)
        return await self._wait_router_bundle_result(signed_txs, target_block, submit_result)

    async def _submit_router_bundle_once(
        self,
        signed_txs: list[bytes],
        target_block: int,
        replacement_uuid: Optional[str] = None,
    ) -> dict:
        assert self.fb is not None
        tx_hashes = [Web3.keccak(tx).hex() for tx in signed_txs]
        logger.info(
            "Submitting router one-block bundle target=%d txHashes=%s replacementUuid=%s",
            target_block,
            ",".join(tx_hashes),
            replacement_uuid or "",
        )
        submitted_results = await asyncio.gather(
            self.fb.send_bundle_all_async(
                signed_txs,
                target_block,
                replacement_uuid=replacement_uuid,
            ),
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
            logger.warning("[ROUTER SUBMIT ERROR] no relay accepted target=%d", target_block)
            return {
                "included": False,
                "tx_hashes": tx_hashes,
                "bundle_hashes": bundle_hashes,
                "bloxroute_bundle_hashes": [
                    str(item.get("bundle_hash", ""))
                    for item in submissions
                    if item and item.get("relay") == "bloXroute" and item.get("bundle_hash")
                ],
                "submissions": [],
            }

        return {
            "included": False,
            "tx_hashes": tx_hashes,
            "bundle_hashes": bundle_hashes,
            "bloxroute_bundle_hashes": [
                str(item.get("bundle_hash", ""))
                for item in submissions
                if item and item.get("relay") == "bloXroute" and item.get("bundle_hash")
            ],
            "submissions": submissions,
        }

    async def _wait_router_bundle_result(
        self,
        signed_txs: list[bytes],
        target_block: int,
        submit_result: dict,
    ) -> dict:
        tx_hashes = submit_result.get("tx_hashes") or [
            Web3.keccak(tx).hex() for tx in signed_txs
        ]
        submissions = submit_result.get("submissions") or []
        if not submissions:
            return {
                **submit_result,
                "included": False,
                "tx_hashes": tx_hashes,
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
                        "[ROUTER INCLUDED] relay=%s block=%d txHash=%s",
                        relay,
                        target_block,
                        receipts[0].transactionHash.hex(),
                    )
                    return True
                logger.info("Router bundle missed via %s block %d", relay, target_block)
            except Exception as exc:
                logger.warning("Router bundle wait/receipt error via %s: %s", relay, exc)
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
                                    "[ROUTER INCLUDED] receipt poll block=%d txHash=%s",
                                    target_block,
                                    tx_hash,
                                )
                                return True
                        except Exception:
                            pass
                    await asyncio.sleep(0.25)
                logger.info("Router bundle missed via receipt poll block %d", target_block)
            except Exception as exc:
                logger.warning("Router bundle receipt poll error: %s", exc)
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
                "Router bundle missed block %d on all relays; not retrying stale tx",
                target_block,
            )
        return {
            "included": included,
            "tx_hashes": tx_hashes,
            "bundle_hashes": submit_result.get("bundle_hashes", []),
            "bloxroute_bundle_hashes": submit_result.get("bloxroute_bundle_hashes", []),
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
        tx_hashes = submit_result.get("tx_hashes") or [Web3.keccak(tx).hex() for tx in signed_txs]
        safe_label = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in label)
        path = os.path.join(
            self._diagnostics_dir,
            f"router_bundle_{target_block}_{tx_hashes[0]}_{safe_label}.json",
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
                    "pair": c.pair.name,
                    "quote_symbol": c.pair.quote_symbol,
                    "route": c.opportunity.route_summary,
                    "firm_quote_legs": self._firm_quote_leg_details(c.profit),
                    "net_profit_quote": c.profit.net_profit_quote,
                    "gross_profit_quote": c.profit.gross_profit_quote,
                    "gas_cost_quote": c.profit.gas_cost_quote,
                    "coinbase_bribe_quote": c.profit.coinbase_bribe_quote,
                    "coinbase_bribe_wei": c.profit.coinbase_bribe_wei,
                    "tx_value_wei": c.tx_value_wei,
                    "native_value_sum_wei": c.native_value_sum_wei,
                    "decoded_coinbase_bribe_wei": c.decoded_coinbase_bribe_wei,
                    "tx": self._jsonify_tx(c.tx),
                }
                for c in candidates
            ],
        }
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
            logger.info("[ROUTER RAW TX SAVED] path=%s", path)
        except Exception as exc:
            logger.warning("[ROUTER RAW TX SAVE ERROR] path=%s err=%s", path, exc)
            return ""
        return path

    def _firm_quote_leg_details(self, pr: RouterProfitResult) -> list[dict]:
        details: list[dict] = []
        for idx, leg in enumerate(pr.legs):
            fq = leg.firm_quote
            details.append(
                {
                    "index": idx,
                    "pool_name": leg.pool_name,
                    "pool_address": leg.pool_address,
                    "zero_for_one": leg.zero_for_one,
                    "amount_specified_raw": leg.amount_specified_raw,
                    "native_amount_in_quote": leg.native_amount_in_quote,
                    "native_amount_out_weth": leg.native_amount_out_weth,
                    "uni_amount_out_quote": leg.uni_amount_out_quote,
                    "gross_profit_quote": leg.gross_profit_quote,
                    "firm_quote": {
                        "token_in": fq.token_in,
                        "token_out": fq.token_out,
                        "amount_in_raw": fq.amount_in_raw,
                        "amount_out_raw": fq.amount_out_raw,
                        "amount_in_human": fq.amount_in_human,
                        "amount_out_human": fq.amount_out_human,
                        "router": fq.router,
                        "value": fq.value,
                        "expiry": fq.expiry,
                        "fetched_at": fq.fetched_at,
                        "calldata_hash": Web3.keccak(hexstr=fq.calldata or "0x").hex(),
                    },
                }
            )
        return details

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

    def _ms_until_target(self, observed_block: int) -> float:
        target_wall_time = self._target_wall_time(observed_block)
        if target_wall_time is None:
            return -1.0
        return (target_wall_time - time.time()) * 1000

    def _target_wall_time(self, observed_block: int) -> Optional[float]:
        target_wall_time = self._block_target_wall_times.get(observed_block)
        if target_wall_time is not None:
            return target_wall_time
        seen = self._block_seen_times.get(observed_block)
        if seen is None:
            return None
        return seen + self.args.block_seconds

    def _block_seen_delay_ms(self, observed_block: int) -> str | float:
        seen = self._block_seen_times.get(observed_block)
        block_timestamp = self._block_timestamps.get(observed_block)
        if seen is None or block_timestamp is None:
            return ""
        return (seen - block_timestamp) * 1000

    def _firm_quote_ms_until_target(
        self,
        pr: Optional[RouterProfitResult],
        observed_block: int,
    ) -> tuple[str | float, str | float]:
        if pr is None:
            return "", ""
        target_wall_time = self._target_wall_time(observed_block)
        if target_wall_time is None:
            return "", ""
        values = [
            (target_wall_time - leg.firm_quote.fetched_at) * 1000
            for leg in pr.legs
            if getattr(leg.firm_quote, "fetched_at", 0)
        ]
        if not values:
            return "", ""
        return min(values), max(values)

    def _firm_quote_shadow_summary(self, pr: Optional[RouterProfitResult]) -> dict:
        if pr is None:
            return {
                "router_targets": [],
                "native_sources": [],
                "native_deadlines": [],
                "calldata_hashes": [],
                "minout_equal_count": 0,
                "minout_mismatch_count": 0,
            }
        routers: list[str] = []
        sources: list[str] = []
        deadlines: list[str] = []
        calldata_hashes: list[str] = []
        minout_equal_count = 0
        minout_mismatch_count = 0
        for leg in pr.legs:
            fq = leg.firm_quote
            if fq.router:
                routers.append(Web3.to_checksum_address(fq.router))
            calldata_hashes.append(Web3.keccak(hexstr=fq.calldata or "0x").hex())
            raw = fq.raw if isinstance(fq.raw, dict) else {}
            orders = raw.get("orders") or []
            if orders and isinstance(orders[0], dict):
                order = orders[0]
                buyer_amount = str(order.get("buyerTokenAmount", ""))
                min_amount = str(order.get("amountOutMinimum", ""))
                if buyer_amount and min_amount and buyer_amount == min_amount:
                    minout_equal_count += 1
                elif buyer_amount or min_amount:
                    minout_mismatch_count += 1
                if order.get("source") is not None:
                    sources.append(str(order.get("source")))
                if order.get("deadlineTimestamp") is not None:
                    deadlines.append(str(order.get("deadlineTimestamp")))
            elif fq.expiry:
                deadlines.append(str(fq.expiry))
        return {
            "router_targets": list(dict.fromkeys(routers)),
            "native_sources": list(dict.fromkeys(sources)),
            "native_deadlines": deadlines,
            "calldata_hashes": calldata_hashes,
            "minout_equal_count": minout_equal_count,
            "minout_mismatch_count": minout_mismatch_count,
        }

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
            logger.warning("[ROUTER BRIBE DECODE ERROR] %s", exc)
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
                logger.warning("[ROUTER BACKGROUND TASK ERROR] %s", exc)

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
                    "[ROUTER BUNDLE STATS V2] label=%s target=%d bundleHash=%s stats=%s rawTxPath=%s",
                    label,
                    target_block,
                    bundle_hash,
                    self._compact_json(stats),
                    raw_tx_path,
                )
            except Exception as exc:
                logger.warning(
                    "[ROUTER BUNDLE STATS V2 ERROR] label=%s target=%d bundleHash=%s err=%s",
                    label,
                    target_block,
                    bundle_hash,
                    exc,
                )
        await self._diagnose_conflicting_bundle(
            signed_txs,
            target_block,
            label,
        )
        for sim_block in (target_block - 1, target_block, target_block + 1):
            try:
                while self.w3.eth.block_number < sim_block and not self.stop.is_set():
                    await asyncio.sleep(0.2)
                started = time.time()
                sim = await asyncio.wait_for(
                    self.fb.simulate_bundle_async(signed_txs, target_block=sim_block),
                    timeout=8.0,
                )
                gas_used = int(sim.get("totalGasUsed") or 0)
                relay = sim.get("_relay", "")
                coinbase_diff = sim.get("coinbaseDiff", "")
                gas_fees = sim.get("gasFees", "")
                eth_to_coinbase = sim.get("ethSentToCoinbase", "")
                logger.info(
                    "[ROUTER MISSED DIAG OK] label=%s originalTarget=%d simBlock=%d "
                    "relay=%s gasUsed=%s expectedCoinbaseBribeWei=%d coinbaseDiff=%s "
                    "gasFees=%s ethSentToCoinbase=%s elapsed=%.0fms",
                    label,
                    target_block,
                    sim_block,
                    relay,
                    gas_used,
                    expected_coinbase_bribe_wei,
                    coinbase_diff,
                    gas_fees,
                    eth_to_coinbase,
                    (time.time() - started) * 1000,
                )
                if txs:
                    await self._trace_coinbase_payment(
                        txs[0],
                        sim_block,
                        label,
                        expected_coinbase_bribe_wei,
                    )
            except Exception as exc:
                logger.warning(
                    "[ROUTER MISSED DIAG ERROR] label=%s originalTarget=%d simBlock=%d err=%s",
                    label,
                    target_block,
                    sim_block,
                    exc,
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
                "[ROUTER CONFLICTING BUNDLE] label=%s target=%d result=%s",
                label,
                target_block,
                self._compact_json(result),
            )
        except Exception as exc:
            logger.warning(
                "[ROUTER CONFLICTING BUNDLE ERROR] label=%s target=%d err=%s",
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
                "[ROUTER BLOXROUTE TRACE SKIP] label=%s target=%d bundleHash=%s reason=max_per_run",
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
                "[ROUTER BLOXROUTE TRACE] label=%s target=%d bundleHash=%s trace=%s rawTxPath=%s",
                label,
                target_block,
                bundle_hash,
                self._compact_json(trace),
                raw_tx_path,
            )
        except Exception as exc:
            logger.warning(
                "[ROUTER BLOXROUTE TRACE ERROR] label=%s target=%d bundleHash=%s err=%s",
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
        raw_unavailable = False
        for bundle_id in bundle_ids[:8]:
            current = [tx for tx in txs if int(tx.get("bundle_index", 0) or 0) == bundle_id]
            competitor_pricing = self._calculate_bundle_pricing(current, base_fee)
            try:
                for tx in current:
                    signed_prior.append(self._fetch_raw_transaction(tx.get("transaction_hash", "")))
            except Exception as exc:
                raw_unavailable = True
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
                    "rawUnavailable": raw_unavailable,
                    "blocksApiLatest": blocks_api.get("latest_block_number"),
                }

        return {
            "conflictType": "NoConflict",
            "targetBundleGasPricing": target_pricing,
            "checkedBundleCount": min(len(bundle_ids), 8),
            "rawUnavailable": raw_unavailable,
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
    ) -> None:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self._debug_trace_coinbase_payment,
                    tx,
                    block_number,
                ),
                timeout=8.0,
            )
            logger.info(
                "[ROUTER TRACE COINBASE] label=%s block=%d coinbase=%s expectedWei=%d "
                "traceValueWei=%d callCount=%d matched=%s",
                label,
                block_number,
                result.get("coinbase", ""),
                expected_coinbase_bribe_wei,
                result.get("value_wei", 0),
                result.get("call_count", 0),
                result.get("value_wei", 0) == expected_coinbase_bribe_wei,
            )
        except Exception as exc:
            logger.warning(
                "[ROUTER TRACE COINBASE ERROR] label=%s block=%d err=%s",
                label,
                block_number,
                exc,
            )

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
            [
                call_tx,
                hex(block_number),
                {"tracer": "callTracer"},
            ],
        )
        if response.get("error"):
            raise RuntimeError(response["error"])
        trace = response.get("result", {})
        value_wei, call_count = self._sum_coinbase_calls(trace, coinbase)
        return {
            "coinbase": coinbase,
            "value_wei": value_wei,
            "call_count": call_count,
        }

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
                *(pair.uni.refresh_full_state(reason="router-live-periodic") for pair in self.pairs)
            )
            logger.info("[FULL_REFRESH] completed in %.0fms", (time.time() - started) * 1000)
        except Exception as exc:
            logger.warning("[FULL_REFRESH ERROR] %s", exc)

    def _write_row(
        self,
        observed_block: int,
        target_block: int,
        pair: RouterPairContext,
        opp: Optional[RouterOpportunity],
        pr: Optional[RouterProfitResult],
        eth_call_ok: bool,
        gas_estimate: Optional[int],
        sim_ok: bool,
        reason: str,
        started: float,
        submitted: bool = False,
        included: bool = False,
        stale: bool = False,
        submit_ms_until_target: Optional[float] = None,
        tx_value_wei: Optional[int] = None,
        native_value_sum_wei: Optional[int] = None,
        expected_coinbase_bribe_wei: Optional[int] = None,
        decoded_coinbase_bribe_wei: Optional[int] = None,
        diag_coinbase_diff: Optional[int] = None,
        diag_eth_sent_to_coinbase: Optional[int] = None,
        diag_gas_fees: Optional[int] = None,
        trace_coinbase_value_wei: Optional[int] = None,
        trace_coinbase_call_count: Optional[int] = None,
        tx_hash: str = "",
        bundle_hashes: str = "",
        raw_tx_path: str = "",
        bundle_stats: str = "",
    ) -> None:
        if self._csv_writer is None:
            return
        firm_quote_min_ms, firm_quote_max_ms = self._firm_quote_ms_until_target(
            pr,
            observed_block,
        )
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "observed_block": observed_block,
            "target_block": target_block,
            "observed_block_timestamp": self._block_timestamps.get(observed_block, ""),
            "target_wall_time": self._target_wall_time(observed_block) or "",
            "block_seen_delay_ms": self._block_seen_delay_ms(observed_block),
            "wait_to_sample_ms": (
                self._block_wait_to_sample_seconds.get(observed_block, "") * 1000
                if observed_block in self._block_wait_to_sample_seconds
                else ""
            ),
            "pair": pair.name,
            "quote_symbol": pair.quote_symbol,
            "route": _route_summary(opp),
            "leg_count": len([leg for leg in opp.legs if leg.size_weth > 0]) if opp else "",
            "screen_size_weth": opp.size_weth if opp else "",
            "screen_net_quote": opp.estimated_profit_quote if opp else "",
            "exact_size_weth": pr.size_weth if pr else "",
            "gross_profit_quote": pr.gross_profit_quote if pr else "",
            "gas_cost_quote": pr.gas_cost_quote if pr else "",
            "coinbase_bribe_quote": pr.coinbase_bribe_quote if pr else "",
            "net_profit_quote": pr.net_profit_quote if pr else "",
            "min_profit_quote": pr.min_profit_quote if pr else "",
            "eth_call_ok": eth_call_ok,
            "eth_call_gas_estimate": gas_estimate or "",
            "bundle_sim_ok": sim_ok,
            "bundle_sim_gas_used": gas_estimate or "",
            "native_value_sum_wei": (
                native_value_sum_wei
                if native_value_sum_wei is not None
                else (sum(int(leg.firm_quote.value or 0) for leg in pr.legs) if pr else "")
            ),
            "coinbase_bribe_wei": pr.coinbase_bribe_wei if pr else "",
            "decoded_coinbase_bribe_wei": (
                decoded_coinbase_bribe_wei
                if decoded_coinbase_bribe_wei is not None
                else (pr.coinbase_bribe_wei if pr else "")
            ),
            "tx_value_wei": (
                tx_value_wei
                if tx_value_wei is not None
                else (
                    sum(int(leg.firm_quote.value or 0) for leg in pr.legs) + pr.coinbase_bribe_wei
                    if pr
                    else ""
                )
            ),
            "diag_expected_coinbase_bribe_wei": (
                expected_coinbase_bribe_wei
                if expected_coinbase_bribe_wei is not None
                else (pr.coinbase_bribe_wei if pr else "")
            ),
            "diag_coinbase_diff": diag_coinbase_diff if diag_coinbase_diff is not None else "",
            "diag_eth_sent_to_coinbase": (
                diag_eth_sent_to_coinbase if diag_eth_sent_to_coinbase is not None else ""
            ),
            "diag_gas_fees": diag_gas_fees if diag_gas_fees is not None else "",
            "trace_coinbase_value_wei": (
                trace_coinbase_value_wei if trace_coinbase_value_wei is not None else ""
            ),
            "trace_coinbase_call_count": (
                trace_coinbase_call_count if trace_coinbase_call_count is not None else ""
            ),
            "tx_hash": tx_hash,
            "bundle_hashes": bundle_hashes,
            "raw_tx_path": raw_tx_path,
            "bundle_stats": bundle_stats,
            "submitted": submitted,
            "included": included,
            "stale": stale,
            "reason": reason,
            "submit_ms_until_target": (
                submit_ms_until_target
                if submit_ms_until_target is not None
                else self._ms_until_target(observed_block)
            ),
            "firm_quote_min_ms_until_target": firm_quote_min_ms,
            "firm_quote_max_ms_until_target": firm_quote_max_ms,
            "cycle_ms": (time.time() - started) * 1000,
        }
        self._csv_writer.writerow(row)
        self._csv_file.flush()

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
        await asyncio.gather(*(pair.native.close() for pair in self.pairs), return_exceptions=True)
        if self._csv_file:
            self._csv_file.close()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live monitor for router/split callback")
    parser.add_argument("--contract", default=os.environ.get("CALLBACK_ROUTER_ARBITRAGE_CONTRACT_ADDRESS", ""))
    parser.add_argument("--submit", action="store_true", help="Actually submit bundles. Omit for dry live simulation.")
    parser.add_argument("--pair", choices=[cfg["name"] for cfg in CALLBACK_PAIR_CONFIGS])
    parser.add_argument(
        "--directions",
        nargs="+",
        default=["buy_native_sell_uni_split"],
        choices=["buy_native_sell_uni_split"],
    )
    parser.add_argument("--pre-block-seconds", type=float, default=7.0)
    parser.add_argument("--block-seconds", type=float, default=12.0)
    parser.add_argument("--full-refresh-seconds", type=float, default=120.0)
    parser.add_argument("--screen-gas-limit", type=int, default=650_000)
    parser.add_argument("--screen-cost-gas-units", type=int, default=450_000)
    parser.add_argument("--tx-gas-limit", type=int, default=900_000)
    parser.add_argument("--priority-fee-gwei", type=float, default=float(PRIORITY_FEE_GWEI))
    parser.add_argument("--min-screen-net-quote", type=float, default=0.0)
    parser.add_argument("--min-submit-net-quote", type=float, default=0.5)
    parser.add_argument("--min-live-profit-quote", type=float, default=0.5)
    parser.add_argument("--direct-submit-min-net-quote", type=float, default=2.0)
    parser.add_argument("--second-firm-quote-seconds", type=float, default=0.0)
    parser.add_argument(
        "--size-variant-multipliers",
        default="",
        help="Comma-separated WETH size multipliers for same-nonce variant submit, e.g. 1,0.8,0.6,0.5.",
    )
    parser.add_argument(
        "--same-nonce-size-variants",
        action="store_true",
        help="Submit size variants as separate one-tx bundles sharing the same nonce.",
    )
    parser.add_argument("--skip-bundle-sim", action="store_true")
    parser.add_argument("--require-multi-leg", action="store_true")
    parser.add_argument("--submit-mode", choices=["best", "bundle-all"], default="best")
    parser.add_argument("--bloxroute-trace-delay-seconds", type=float, default=660.0)
    parser.add_argument("--bloxroute-trace-max-per-run", type=int, default=20)
    parser.add_argument("--csv-path", default="")
    parser.add_argument("--log-label", default="default")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    if not args.contract:
        parser.error("--contract or CALLBACK_ROUTER_ARBITRAGE_CONTRACT_ADDRESS is required")
    return args


def main() -> None:
    args = _parse_args()
    log_path = _setup_logging(args.log_level, args.log_label)
    logger.info("log: %s", log_path)
    raise SystemExit(asyncio.run(CallbackRouterMonitor(args).run()))


if __name__ == "__main__":
    main()
