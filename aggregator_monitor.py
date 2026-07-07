"""
aggregator_monitor.py - Live monitor for USDC-only Native/Morpho/1inch arb.

This is intentionally isolated from callback and flashloan strategies.

Execution route:
  Morpho flashLoan USDC -> 1inch USDC/WETH -> Native WETH/USDC -> repay USDC.

Submission mode:
  Direct raw transaction submission via ETH_RPC_HTTP. No Flashbots simulation.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from web3 import Web3

from aggregator_dry_run import _decode_error
from config.settings import ETH_RPC_HTTP, USDC_ADDRESS
from executor.aggregator_trade_executor import AggregatorTradeExecutor
from feeds.native_rfq import NativeRFQClient
from feeds.okx_client import OKXClient
from feeds.oneinch_client import ONEINCH_ROUTER_V6, OneInchClient
from feeds.zerox_client import ZeroXClient
from optimizer.aggregator_opportunity_detector import AggregatorOpportunityDetector
from optimizer.aggregator_profit_calculator import AggregatorProfitCalculator
from optimizer.callback_profit_calculator import CallbackProfitCalculator

logger = logging.getLogger(__name__)


CSV_FIELDS = [
    "ts",
    "block",
    "cycle",
    "provider",
    "screen_candidates",
    "exact_candidates",
    "best_flash_usdc",
    "best_size_weth",
    "screen_net",
    "exact_gross",
    "exact_gas",
    "exact_bribe",
    "exact_net",
    "refined_gas_units",
    "refined_gas",
    "refined_bribe",
    "refined_net",
    "min_profit",
    "eth_call_1",
    "eth_call_2",
    "submitted",
    "tx_hash",
    "receipt_status",
    "error",
    "latency_ms",
]


def setup_logging(label: str) -> tuple[str, str]:
    Path("logs").mkdir(exist_ok=True)
    Path("reports").mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/aggregator_monitor_{label}_{stamp}.log"
    csv_path = f"reports/aggregator_opportunities_{label}_{stamp}.csv"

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
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=CSV_FIELDS).writeheader()

    return log_path, csv_path


def append_csv(path: str, row: dict[str, Any]) -> None:
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})


def gas_and_price(w3: Web3, native: NativeRFQClient, priority_fee_gwei: float) -> tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = int(block["baseFeePerGas"])
    priority = Web3.to_wei(priority_fee_gwei, "gwei")
    cost_gas_gwei = (base_fee * 1.05 + priority) / 1e9
    price = native.orderbook.best_sell_price() if native.orderbook else 0
    if price <= 0:
        price = native.orderbook.best_buy_price() if native.orderbook else 0
    if price <= 0:
        price = 2000.0
    return cost_gas_gwei, price


def pending_tx_exists(w3: Web3, address: str) -> bool:
    latest = w3.eth.get_transaction_count(address, "latest")
    pending = w3.eth.get_transaction_count(address, "pending")
    return pending > latest


def build_providers(names: str) -> list[object]:
    providers: list[object] = []
    for raw_name in names.split(","):
        name = raw_name.strip().lower()
        if not name:
            continue
        if name in ("1inch", "oneinch"):
            providers.append(OneInchClient())
        elif name in ("0x", "zerox"):
            try:
                providers.append(ZeroXClient())
            except ValueError as exc:
                logger.warning("[PROVIDER SKIP] 0x unavailable: %s", exc)
        elif name == "okx":
            try:
                providers.append(OKXClient())
            except ValueError as exc:
                logger.warning("[PROVIDER SKIP] OKX unavailable: %s", exc)
        else:
            logger.warning("[PROVIDER SKIP] unknown provider %s", raw_name)
    if not providers:
        raise ValueError("No aggregator providers available")
    return providers


async def wait_for_next_sample(w3: Web3, args: argparse.Namespace, last_block: int | None) -> int:
    if args.mode == "interval":
        await asyncio.sleep(args.interval)
        while True:
            try:
                return int(w3.eth.block_number)
            except Exception as exc:
                logger.warning("[RPC] block_number failed in interval mode: %s", exc)
                await asyncio.sleep(1.0)

    while True:
        try:
            block = int(w3.eth.block_number)
        except Exception as exc:
            logger.warning("[RPC] block_number failed: %s", exc)
            await asyncio.sleep(1.0)
            continue
        if last_block is None or block > last_block:
            wait = max(0.0, args.block_seconds - args.pre_block_seconds)
            logger.info("[BLOCK] #%d seen; waiting %.2fs before sampling", block, wait)
            await asyncio.sleep(wait)
            return block
        await asyncio.sleep(0.2)


async def run_cycle(
    cycle: int,
    observed_block: int,
    args: argparse.Namespace,
    csv_path: str,
    native: NativeRFQClient,
    providers: list[object],
    executor: AggregatorTradeExecutor,
) -> None:
    started = time.time()
    row: dict[str, Any] = {
        "ts": datetime.utcnow().isoformat(timespec="seconds"),
        "block": observed_block,
        "cycle": cycle,
    }
    try:
        if pending_tx_exists(executor.w3, executor.account.address):
            logger.warning("[PENDING] wallet has pending tx; skipping new direct submit")
            row["error"] = "pending_tx_exists"
            return

        await native.update_orderbook()
        gas_gwei, eth_usdc = gas_and_price(executor.w3, native, args.priority_fee_gwei)
        screen_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_usdc,
            args.screen_gas_limit,
        )
        detector = AggregatorOpportunityDetector(
            native,
            providers=providers,
            taker=executor.contract_addr,
        )
        candidates = await detector.find_top_candidates(
            screen_gas_cost,
            min_profit_quote=args.min_screen_net_quote,
            limit=args.exact_candidates,
            gas_price_gwei=gas_gwei,
            eth_price_quote=eth_usdc,
        )
        if not candidates:
            logger.info("[NO_CANDIDATE]")
            row["error"] = "no_candidate"
            return

        best = candidates[0]
        row.update(
            provider=best.provider,
            screen_candidates=len(candidates),
            best_flash_usdc=best.flash_amount_usdc,
            best_size_weth=best.size_weth,
            screen_net=best.estimated_profit_quote,
        )
        logger.info(
            "[SCREEN BEST] provider=%s flash=%.2fUSDC size=%.6fW screenNet=%.4f "
            "native=%.2f aggCost=%.2f gas=%s route=%s",
            best.provider,
            best.flash_amount_usdc,
            best.size_weth,
            best.estimated_profit_quote,
            best.native_vwap,
            best.aggregator_vwap,
            best.provider_gas_units or args.screen_gas_limit,
            best.route_summary or "-",
        )

        calculator = AggregatorProfitCalculator(native, providers=providers)
        refined_options: list[tuple[Any, dict]] = []
        for rank, candidate in enumerate(candidates, start=1):
            exact = await calculator.evaluate(
                candidate.flash_amount_usdc,
                executor.contract_addr,
                gas_gwei,
                eth_usdc,
                candidate.provider_gas_units or args.screen_gas_limit,
                min_live_profit_quote=args.min_live_profit_quote,
                slippage_bps=args.slippage_bps,
                provider_name=candidate.provider,
            )
            if exact is None:
                logger.info(
                    "[EXACT SKIP] rank=%d provider=%s flash=%.2f reason=exact_quote_failed",
                    rank,
                    candidate.provider,
                    candidate.flash_amount_usdc,
                )
                continue

            logger.info(
                "[EXACT] rank=%d provider=%s flash=%.2fUSDC weth=%.8f nativeOut=%.6f "
                "gross=%.4f gas=%.4f bribe=%.4f net=%.4f",
                rank,
                exact.provider,
                exact.aggregator_amount_in_usdc,
                exact.aggregator_amount_out_weth,
                exact.native_amount_out_usdc,
                exact.gross_profit_quote,
                exact.gas_cost_quote,
                exact.coinbase_bribe_quote,
                exact.net_profit_quote,
            )

            if time.time() - exact.native_firm_quote.fetched_at > args.max_firm_quote_age:
                logger.info("[EXACT SKIP] rank=%d provider=%s reason=firm_quote_too_old", rank, exact.provider)
                continue

            tx = executor.build_tx(exact, gas_limit=args.tx_gas_limit)
            try:
                call_1 = executor.eth_call(tx)
            except Exception as exc:
                logger.warning(
                    "[ETH_CALL 1 ERROR] rank=%d provider=%s %s raw=%s",
                    rank,
                    exact.provider,
                    _decode_error(exc),
                    exc,
                )
                continue

            logger.info("[ETH_CALL 1 OK] rank=%d provider=%s gas=%d", rank, exact.provider, call_1["gas_estimate"])
            refined = calculator.reprice_existing(
                exact,
                gas_gwei,
                eth_usdc,
                call_1["gas_estimate"],
                args.min_live_profit_quote,
            )
            refined_options.append((refined, call_1))

        row["exact_candidates"] = len(refined_options)
        if not refined_options:
            row["error"] = "no_exact_eth_call_ok"
            return

        refined, call_1 = max(refined_options, key=lambda item: item[0].net_profit_quote)
        row.update(
            provider=refined.provider,
            exact_gross=refined.gross_profit_quote,
            exact_gas=refined.gas_cost_quote,
            exact_bribe=refined.coinbase_bribe_quote,
            exact_net=refined.net_profit_quote,
            refined_gas_units=call_1["gas_estimate"],
            refined_gas=refined.gas_cost_quote,
            refined_bribe=refined.coinbase_bribe_quote,
            refined_net=refined.net_profit_quote,
            min_profit=refined.min_profit_quote,
            eth_call_1="ok",
        )

        if refined.net_profit_quote < args.min_submit_net_quote:
            logger.info(
                "[SKIP] provider=%s refinedNet=%.4f below minSubmit=%.4f",
                refined.provider,
                refined.net_profit_quote,
                args.min_submit_net_quote,
            )
            row["error"] = "below_min_submit_net"
            return

        if time.time() - refined.native_firm_quote.fetched_at > args.max_firm_quote_age:
            row["error"] = "firm_quote_too_old_before_final_call"
            return

        final_tx = executor.build_tx(refined, gas_limit=args.tx_gas_limit)
        call_2 = executor.eth_call(final_tx)
        row["eth_call_2"] = "ok"
        logger.info(
            "[ETH_CALL 2 OK] provider=%s gas=%d refinedNet=%.4f minProfit=%.4f bribe=%.4f",
            refined.provider,
            call_2["gas_estimate"],
            refined.net_profit_quote,
            refined.min_profit_quote,
            refined.coinbase_bribe_quote,
        )

        if not args.live_submit:
            logger.warning("[DRY] live submit disabled; would submit now")
            row["submitted"] = "dry"
            return

        raw = executor.sign_transaction(final_tx)
        tx_hash = executor.w3.eth.send_raw_transaction(raw).hex()
        row["submitted"] = "yes"
        row["tx_hash"] = tx_hash
        logger.warning("[SUBMITTED DIRECT] tx=%s refinedNet=%.4f", tx_hash, refined.net_profit_quote)

        try:
            receipt = executor.w3.eth.wait_for_transaction_receipt(
                tx_hash,
                timeout=args.wait_receipt_seconds,
                poll_latency=0.5,
            )
            row["receipt_status"] = int(receipt["status"])
            logger.warning(
                "[RECEIPT] tx=%s status=%s gasUsed=%s block=%s",
                tx_hash,
                receipt["status"],
                receipt.get("gasUsed"),
                receipt.get("blockNumber"),
            )
        except Exception as exc:
            row["receipt_status"] = "pending"
            logger.warning("[RECEIPT PENDING] tx=%s err=%s", tx_hash, exc)
    except Exception as exc:
        decoded = _decode_error(exc)
        row["error"] = decoded
        logger.warning("[CYCLE ERROR] %s raw=%s", decoded, exc)
    finally:
        row["latency_ms"] = int((time.time() - started) * 1000)
        append_csv(csv_path, row)
        logger.info("[CYCLE %d] done in %dms", cycle, row["latency_ms"])


async def run(args: argparse.Namespace) -> int:
    log_path, csv_path = setup_logging(args.label)
    contract = args.contract or os.environ.get("AGG_CONTRACT_ADDRESS", "")
    if not contract:
        raise ValueError("Missing AGG_CONTRACT_ADDRESS or --contract")

    native = NativeRFQClient(
        quote_address=USDC_ADDRESS,
        quote_symbol="USDC",
        quote_decimals=6,
    )
    providers = build_providers(args.providers)
    executor = AggregatorTradeExecutor(contract)
    try:
        logger.info("=" * 72)
        logger.info("AGGREGATOR MONITOR - USDC Native/Morpho/1inch")
        logger.info("  wallet        : %s", executor.account.address)
        logger.info("  contract      : %s", contract)
        logger.info("  providers     : %s", ", ".join(getattr(p, "name", p.__class__.__name__) for p in providers))
        logger.info("  1inch         : %s", ONEINCH_ROUTER_V6)
        logger.info("  rpc           : %s", ETH_RPC_HTTP)
        logger.info("  mode          : %s", args.mode)
        logger.info("  liveSubmit    : %s", args.live_submit)
        logger.info("  minSubmitNet  : %.4f USDC", args.min_submit_net_quote)
        logger.info("  log           : %s", log_path)
        logger.info("  csv           : %s", csv_path)
        logger.info("=" * 72)

        last_block = None
        cycle = 0
        while args.max_cycles <= 0 or cycle < args.max_cycles:
            observed_block = await wait_for_next_sample(executor.w3, args, last_block)
            last_block = observed_block
            cycle += 1
            await run_cycle(cycle, observed_block, args, csv_path, native, providers, executor)
    finally:
        await native.close()
        for provider in providers:
            close = getattr(provider, "close", None)
            if close is not None:
                await close()
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live USDC Native/Morpho/1inch monitor")
    parser.add_argument("--contract", default=os.environ.get("AGG_CONTRACT_ADDRESS", ""))
    parser.add_argument("--label", default=os.environ.get("AGG_MONITOR_LABEL", "direct"))
    parser.add_argument("--mode", choices=["block", "interval"], default=os.environ.get("AGG_MODE", "block"))
    parser.add_argument("--interval", type=float, default=float(os.environ.get("AGG_INTERVAL", "12")))
    parser.add_argument("--pre-block-seconds", type=float, default=float(os.environ.get("AGG_PRE_BLOCK_SECONDS", "7")))
    parser.add_argument("--block-seconds", type=float, default=float(os.environ.get("AGG_BLOCK_SECONDS", "12")))
    parser.add_argument("--priority-fee-gwei", type=float, default=float(os.environ.get("AGG_PRIORITY_FEE_GWEI", "5")))
    parser.add_argument("--screen-gas-limit", type=int, default=int(os.environ.get("AGG_SCREEN_GAS_LIMIT", "300000")))
    parser.add_argument("--tx-gas-limit", type=int, default=int(os.environ.get("AGG_GAS_LIMIT", "1200000")))
    parser.add_argument("--min-screen-net-quote", type=float, default=float(os.environ.get("AGG_MIN_SCREEN_NET_QUOTE", "-20")))
    parser.add_argument("--min-live-profit-quote", type=float, default=float(os.environ.get("AGG_MIN_LIVE_PROFIT_QUOTE", "0.5")))
    parser.add_argument("--min-submit-net-quote", type=float, default=float(os.environ.get("AGG_MIN_SUBMIT_NET_QUOTE", "0.5")))
    parser.add_argument("--slippage-bps", type=int, default=int(os.environ.get("AGG_SLIPPAGE_BPS", "50")))
    parser.add_argument("--max-firm-quote-age", type=float, default=float(os.environ.get("AGG_MAX_FIRM_QUOTE_AGE", "10")))
    parser.add_argument("--wait-receipt-seconds", type=float, default=float(os.environ.get("AGG_WAIT_RECEIPT_SECONDS", "24")))
    parser.add_argument("--max-cycles", type=int, default=int(os.environ.get("AGG_MAX_CYCLES", "0")))
    parser.add_argument("--providers", default=os.environ.get("AGG_PROVIDERS", "1inch,0x"))
    parser.add_argument("--exact-candidates", type=int, default=int(os.environ.get("AGG_EXACT_CANDIDATES", "2")))
    parser.add_argument("--live-submit", action="store_true", default=os.environ.get("AGG_LIVE_SUBMIT", "0") == "1")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
