"""
callback_router_dry_run.py - Chain-off Native/Uniswap split-route dry run.

This script does not fetch firm quotes, build calldata, or submit transactions.
It answers the first router-strategy question:

  If we buy/sell WETH on Native, would splitting the Uniswap leg across the
  configured WETH/USDT or WETH/USDC V3 pools improve the opportunity?

Run with the project environment:
  /Users/wangjiashu/quant_env/bin/python callback_router_dry_run.py
"""

import argparse
import asyncio
import logging
import os
import sys
import time
from datetime import datetime
from typing import Tuple

from eth_account import Account
from web3 import Web3

from config.settings import (
    CALLBACK_GAS_LIMIT,
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIVATE_KEY,
    PRIORITY_FEE_GWEI,
)
from executor.callback_router_executor import CallbackRouterExecutor
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import CallbackOpportunityDetector
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import CallbackRouterDetector
from optimizer.callback_router_profit_calculator import CallbackRouterProfitCalculator

ARCHIVE_DIR = "archive"
logger = logging.getLogger(__name__)


def _setup_logging() -> str:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(ARCHIVE_DIR, f"callback_router_dry_run_{stamp}.log")

    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()

    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    root.addHandler(fh)
    return log_path


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> Tuple[float, float]:
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee = 2 * base_fee + priority
    max_fee_gwei = max_fee / 1e9
    if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )

    cost_gas_gwei = (base_fee * 1.05 + priority) / 1e9
    eth_quote = uni.get_spot_price()
    if eth_quote <= 0:
        raise ValueError("Uniswap spot price not available")
    return cost_gas_gwei, eth_quote


def _wallet_address() -> str:
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _eth_call_router(
    w3: Web3,
    from_addr: str,
    contract_addr: str,
    calldata: str,
    value: int,
) -> dict:
    call_tx = {
        "from": Web3.to_checksum_address(from_addr),
        "to": Web3.to_checksum_address(contract_addr),
        "data": calldata,
        "value": value,
    }
    started = time.time()
    result = w3.eth.call(call_tx, "latest")
    elapsed_ms = (time.time() - started) * 1000
    gas_estimate = None
    try:
        gas_estimate = w3.eth.estimate_gas(call_tx)
    except Exception as exc:
        logger.warning("eth_estimateGas failed after successful router eth_call: %s", exc)
    return {
        "ok": True,
        "return": result.hex(),
        "elapsed_ms": elapsed_ms,
        "gas_estimate": gas_estimate,
        "calldata_bytes": (len(calldata) - 2) // 2,
    }


async def _evaluate_pair(args: argparse.Namespace, cfg: dict, w3: Web3) -> None:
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

    try:
        logger.info("-" * 72)
        logger.info("Pair %s: fetching Native orderbook + initializing pools", cfg["name"])
        await asyncio.gather(native.update_orderbook(), uni.initialize())

        logger.info(
            "Pool summary: %s",
            " | ".join(f"{p['name']}={p['price']:.2f}" for p in uni.pool_summary()),
        )

        gas_gwei, eth_quote = _gas_and_eth_price(w3, uni)
        gas_cost_quote = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=args.gas_limit,
        )
        logger.info(
            "Gas input: costGasPrice=%.2fgwei eth=%.2f callbackGas=%d cost≈%.4f %s",
            gas_gwei,
            eth_quote,
            args.gas_limit,
            gas_cost_quote,
            cfg["quote_symbol"],
        )

        router_detector = CallbackRouterDetector(native, uni)
        router_best = router_detector.find_best_candidate(
            gas_cost_quote,
            directions=args.directions,
        )
        single_best = CallbackOpportunityDetector(native, uni).find_best_candidate(gas_cost_quote)

        if router_best is None:
            logger.info("[ROUTER] no split candidate found")
        else:
            logger.info(
                "[ROUTER BEST] dir=%s size=%.6fW native=%.4f amm=%.4f "
                "spread=%.2fbps estNet=%.4f %s",
                router_best.direction,
                router_best.size_weth,
                router_best.native_vwap,
                router_best.amm_vwap,
                router_best.spread_bps,
                router_best.estimated_profit_quote,
                cfg["quote_symbol"],
            )
            for leg in router_best.legs:
                if leg.size_weth <= 0:
                    continue
                logger.info(
                    "  leg pool=%s size=%.6fW pct=%.2f%% quote=%.4f",
                    leg.pool_name,
                    leg.size_weth,
                    leg.pct,
                    leg.quote_amount,
                )

        if single_best is None:
            logger.info("[SINGLE BASELINE] no single-pool candidate found")
        else:
            logger.info(
                "[SINGLE BASELINE] dir=%s pool=%s size=%.6fW native=%.4f uni=%.4f "
                "spread=%.2fbps estNet=%.4f %s",
                single_best.direction,
                single_best.pool_name,
                single_best.size_weth,
                single_best.native_vwap,
                single_best.uni_vwap,
                single_best.spread_bps,
                single_best.estimated_profit_quote,
                cfg["quote_symbol"],
            )

        if router_best and single_best:
            delta = router_best.estimated_profit_quote - single_best.estimated_profit_quote
            logger.info("[DELTA] router - single = %.4f %s", delta, cfg["quote_symbol"])

        if not args.contract:
            logger.info("[ROUTER EXEC] skipped: pass --contract to fetch firm quotes and eth_call")
            return
        if router_best is None:
            return

        calculator = CallbackRouterProfitCalculator(
            native,
            uni,
            quote_address=cfg["quote_address"],
            quote_decimals=cfg["quote_decimals"],
            quote_symbol=cfg["quote_symbol"],
        )
        pr = await calculator.evaluate(
            router_best,
            Web3.to_checksum_address(args.contract),
            gas_gwei,
            eth_quote,
            gas_units=args.gas_limit,
            min_live_profit_quote=args.min_live_profit_quote,
        )
        if pr is None:
            logger.warning("[ROUTER EXACT] firm quote / exact profit evaluation failed")
            return

        logger.info(
            "[ROUTER EXACT] legs=%d nativeIn=%.6f %s weth=%.6f "
            "uniOut=%.6f gross=%.4f gas=%.4f bribe=%.4f net=%.4f minProfit=%.4f",
            len(pr.legs),
            pr.native_amount_in_quote,
            cfg["quote_symbol"],
            pr.native_amount_out_weth,
            pr.uni_amount_out_quote,
            pr.gross_profit_quote,
            pr.gas_cost_quote,
            pr.coinbase_bribe_quote,
            pr.net_profit_quote,
            pr.min_profit_quote,
        )
        for idx, leg in enumerate(pr.legs, start=1):
            logger.info(
                "  exactLeg[%d] pool=%s amountSpecified=%d nativeIn=%.6f %s "
                "nativeOut=%.8fW uniOut=%.6f gross=%.4f router=%s",
                idx,
                leg.pool_name,
                leg.amount_specified_raw,
                leg.native_amount_in_quote,
                cfg["quote_symbol"],
                leg.native_amount_out_weth,
                leg.uni_amount_out_quote,
                leg.gross_profit_quote,
                leg.firm_quote.router,
            )

        executor = CallbackRouterExecutor(contract_addr=Web3.to_checksum_address(args.contract))
        calldata = executor.build_calldata(pr)
        value = sum(leg.firm_quote.value for leg in pr.legs) + pr.coinbase_bribe_wei
        logger.info(
            "[ROUTER CALLDATA] bytes=%d selector=%s value=%d",
            (len(calldata) - 2) // 2,
            calldata[:10],
            value,
        )
        if args.simulate == "none":
            return

        try:
            sim = _eth_call_router(w3, _wallet_address(), args.contract, calldata, value)
            logger.info(
                "[ROUTER ETH_CALL OK] gas_estimate=%s elapsed=%.0fms calldataBytes=%d",
                sim["gas_estimate"],
                sim["elapsed_ms"],
                sim["calldata_bytes"],
            )
        except Exception as exc:
            logger.warning("[ROUTER ETH_CALL ERROR] %s", exc)
    finally:
        await native.close()


async def _run(args: argparse.Namespace) -> int:
    log_path = _setup_logging()
    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))

    logger.info("=" * 72)
    logger.info("CALLBACK ROUTER DRY RUN - route analysis only, no tx submission")
    logger.info("  rpc          : %s", ETH_RPC_HTTP)
    logger.info("  directions   : %s", ",".join(args.directions))
    logger.info("  log          : %s", log_path)
    logger.info("=" * 72)

    for cfg in CALLBACK_PAIR_CONFIGS:
        if args.pair and cfg["name"].lower() != args.pair.lower():
            continue
        await _evaluate_pair(args, cfg, w3)

    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dry-run Native/Uniswap split-route detector")
    parser.add_argument(
        "--pair",
        choices=[cfg["name"] for cfg in CALLBACK_PAIR_CONFIGS],
        help="Optional single pair to evaluate.",
    )
    parser.add_argument(
        "--directions",
        nargs="+",
        default=["buy_native_sell_uni_split"],
        choices=["buy_native_sell_uni_split", "buy_uni_split_sell_native"],
        help="Router directions to evaluate.",
    )
    parser.add_argument(
        "--gas-limit",
        type=int,
        default=CALLBACK_GAS_LIMIT,
        help="Gas units used for chain-off net-profit screening.",
    )
    parser.add_argument(
        "--contract",
        default=os.environ.get("CALLBACK_ROUTER_ARBITRAGE_CONTRACT_ADDRESS", ""),
        help="NativeRouterCallbackArb address. If omitted, only route analysis is run.",
    )
    parser.add_argument(
        "--simulate",
        choices=["none", "eth-call"],
        default="eth-call",
        help="Simulation to run after calldata construction.",
    )
    parser.add_argument(
        "--min-live-profit-quote",
        type=float,
        default=float(os.environ.get("MIN_LIVE_PROFIT_QUOTE", "0.5")),
        help="Desired wallet-level min live profit in quote token.",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
