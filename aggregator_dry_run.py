"""
aggregator_dry_run.py - USDC-only Native/Morpho/1inch dry run.

No transaction is submitted. With --contract it builds real calldata and runs
eth_call/estimateGas against NativeMorphoAggregatorArb.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
from datetime import datetime

from web3 import Web3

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

ERROR_SELECTORS = {
    "0x466d7fef": "InvalidRouter()",
    "0x4e88422a": "InsufficientProfit(uint256 actual,uint256 minimum)",
    "0x104a3769": "InsufficientWeth(uint256 actual,uint256 expected)",
    "0xd0bbd5ad": "AggregatorCallFailed()",
    "0x25ab6564": "NativeCallFailed()",
    "0xe051494a": "InsufficientAggregatorOut(uint256 actual,uint256 minimum)",
}


def _decode_error(exc: Exception) -> str:
    text = str(exc)
    for selector, name in ERROR_SELECTORS.items():
        if selector in text:
            match = re.search(rf"{selector[2:]}([0-9a-fA-F]{{128}})", text)
            if match:
                payload = match.group(1)
                first = int(payload[:64], 16)
                second = int(payload[64:], 16)
                if selector == "0x4e88422a":
                    return f"{name} actual={first / 1e6:.6f}USDC minimum={second / 1e6:.6f}USDC"
                if selector == "0x104a3769":
                    return f"{name} actual={first / 1e18:.8f}WETH expected={second / 1e18:.8f}WETH"
            return name
    return text


def _setup_logging() -> str:
    os.makedirs("archive", exist_ok=True)
    path = f"archive/aggregator_dry_run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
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
    fh = logging.FileHandler(path, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    return path


def _build_providers(names: str) -> list[object]:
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


def _gas_and_price(w3: Web3, native: NativeRFQClient, priority_fee_gwei: float) -> tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(priority_fee_gwei, "gwei")
    cost_gas_gwei = (base_fee * 1.05 + priority) / 1e9
    price = native.orderbook.best_buy_price() if native.orderbook else 0
    if price <= 0:
        price = 2000.0
    return cost_gas_gwei, price


async def run(args: argparse.Namespace) -> int:
    log_path = _setup_logging()
    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
    contract = args.contract or os.environ.get("AGG_CONTRACT_ADDRESS", "")
    native = NativeRFQClient(
        quote_address=USDC_ADDRESS,
        quote_symbol="USDC",
        quote_decimals=6,
    )
    providers = _build_providers(args.providers)
    try:
        logger.info("=" * 72)
        logger.info("AGGREGATOR DRY RUN - USDC only, no submit")
        logger.info("  wallet    : %s", os.environ.get("AGG_WALLET_ADDRESS", "<missing>"))
        logger.info("  contract  : %s", contract or "<route screen only>")
        logger.info("  providers : %s", ", ".join(getattr(p, "name", p.__class__.__name__) for p in providers))
        logger.info("  1inch     : %s", ONEINCH_ROUTER_V6)
        logger.info("  log       : %s", log_path)
        logger.info("=" * 72)

        logger.info("Fetching Native USDC/WETH orderbook...")
        await native.update_orderbook()
        gas_gwei, eth_usdc = _gas_and_price(w3, native, args.priority_fee_gwei)
        screen_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_usdc,
            args.screen_gas_limit,
        )
        logger.info(
            "Gas input: costGasPrice=%.3fgwei eth≈%.2f USDC screenGas=%d cost≈%.4f USDC",
            gas_gwei,
            eth_usdc,
            args.screen_gas_limit,
            screen_gas_cost,
        )

        detector = AggregatorOpportunityDetector(
            native,
            providers=providers,
            taker=Web3.to_checksum_address(contract) if contract else None,
        )
        best = await detector.find_best_candidate(
            screen_gas_cost,
            min_profit_quote=args.min_screen_net_quote,
        )
        if best is None:
            logger.info("No Native/1inch screen candidate.")
            return 0

        logger.info(
            "[SCREEN BEST] flash=%.6fUSDC size=%.6fW oneInchCost=%.6f USDC "
            "nativeOut=%.6f USDC native=%.4f oneInchCost=%.4f spread=%.2fbps estNet=%.4f",
            best.flash_amount_usdc,
            best.size_weth,
            best.aggregator_cost_usdc,
            best.native_out_usdc,
            best.native_vwap,
            best.aggregator_vwap,
            best.spread_bps,
            best.estimated_profit_quote,
        )
        logger.info("[SCREEN PROVIDER] %s", best.provider)

        if not contract:
            logger.info("Pass --contract <addr> after deploy to fetch firm quote + build calldata + eth_call.")
            return 0

        calculator = AggregatorProfitCalculator(native, providers=providers)
        pr = await calculator.evaluate(
            best.flash_amount_usdc,
            Web3.to_checksum_address(contract),
            gas_gwei,
            eth_usdc,
            gas_units=args.screen_gas_limit,
            min_live_profit_quote=args.min_live_profit_quote,
            slippage_bps=args.slippage_bps,
            provider_name=best.provider,
        )
        if pr is None:
            logger.warning("[EXACT] failed to produce exact Native firm quote + 1inch calldata")
            return 1

        logger.info(
            "[EXACT] flash=%.6f USDC aggOut=%.8fW nativeOut=%.6f USDC "
            "gross=%.4f gas=%.4f bribe=%.4f net=%.4f minProfit=%.4f",
            pr.aggregator_amount_in_usdc,
            pr.aggregator_amount_out_weth,
            pr.native_amount_out_usdc,
            pr.gross_profit_quote,
            pr.gas_cost_quote,
            pr.coinbase_bribe_quote,
            pr.net_profit_quote,
            pr.min_profit_quote,
        )
        logger.info(
            "[ROUTERS] native=%s aggregator=%s nativeValue=%d aggValue=%d",
            pr.native_firm_quote.router,
            pr.aggregator_swap.router,
            pr.native_firm_quote.value,
            pr.aggregator_swap.value,
        )

        executor = AggregatorTradeExecutor(contract)
        tx = executor.build_tx(pr, gas_limit=args.tx_gas_limit)
        logger.info(
            "[CALLDATA] bytes=%d selector=%s value=%d",
            (len(tx["data"]) - 2) // 2,
            tx["data"][:10],
            tx["value"],
        )

        try:
            call = executor.eth_call(tx)
            logger.info(
                "[ETH_CALL OK] gas_estimate=%d calldataBytes=%d",
                call["gas_estimate"],
                call["calldata_bytes"],
            )
            refined = calculator.reprice_existing(
                pr,
                gas_gwei,
                eth_usdc,
                call["gas_estimate"],
                args.min_live_profit_quote,
            )
            logger.info(
                "[GAS_REFINE] gas=%d gross=%.4f gasCost=%.4f bribe=%.4f "
                "net=%.4f minProfit=%.4f",
                call["gas_estimate"],
                refined.gross_profit_quote,
                refined.gas_cost_quote,
                refined.coinbase_bribe_quote,
                refined.net_profit_quote,
                refined.min_profit_quote,
            )
        except Exception as exc:
            decoded = _decode_error(exc)
            logger.warning("[ETH_CALL ERROR] %s raw=%s", decoded, exc)
            if "InvalidRouter" in decoded:
                logger.warning(
                    "Allowlist Native router first: "
                    "cast send %s 'setNativeRouter(address,bool)' %s true "
                    "--private-key \"$AGG_PRIVATE_KEY\" --rpc-url \"$ETH_RPC_HTTP\"",
                    contract,
                    pr.native_firm_quote.router,
                )
            return 1
    finally:
        await native.close()
        for provider in providers:
            close = getattr(provider, "close", None)
            if close is not None:
                await close()
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dry-run Native/Morpho/1inch aggregator arb")
    parser.add_argument("--contract", default=os.environ.get("AGG_CONTRACT_ADDRESS", ""))
    parser.add_argument("--priority-fee-gwei", type=float, default=float(os.environ.get("AGG_PRIORITY_FEE_GWEI", "5")))
    parser.add_argument("--screen-gas-limit", type=int, default=int(os.environ.get("AGG_SCREEN_GAS_LIMIT", "300000")))
    parser.add_argument("--tx-gas-limit", type=int, default=int(os.environ.get("AGG_GAS_LIMIT", "1200000")))
    parser.add_argument("--min-screen-net-quote", type=float, default=float(os.environ.get("AGG_MIN_SCREEN_NET_QUOTE", "-10")))
    parser.add_argument("--min-live-profit-quote", type=float, default=float(os.environ.get("AGG_MIN_LIVE_PROFIT_QUOTE", "0.5")))
    parser.add_argument("--slippage-bps", type=int, default=int(os.environ.get("AGG_SLIPPAGE_BPS", "50")))
    parser.add_argument("--providers", default=os.environ.get("AGG_PROVIDERS", "1inch,0x"))
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
