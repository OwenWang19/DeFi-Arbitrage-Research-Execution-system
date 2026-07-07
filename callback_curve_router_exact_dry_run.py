"""
callback_curve_router_exact_dry_run.py - Exact dry-run for Curve router candidates.

No calldata, no eth_call, no submit. This script answers whether a Curve shadow
candidate survives Native firm quote repricing.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from web3 import Web3

from config.settings import (
    CALLBACK_PAIR_CONFIGS,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIORITY_FEE_GWEI,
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


@dataclass
class CurveDryRunContext:
    final_quote_symbol: str
    final_pair_name: str
    opposite_quote_symbol: str
    final_quote_address: str
    final_quote_decimals: int
    native: NativeRFQClient
    opposite_native: NativeRFQClient
    same_uni: UniswapV3Monitor
    opposite_uni: UniswapV3Monitor
    detector: CallbackCurveRouterDetector
    calculator: CallbackCurveRouterProfitCalculator


def _setup_logging(level: str) -> str:
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = f"logs/callback_curve_router_exact_dry_run_{stamp}.log"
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
        backupCount=3,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    return log_path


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
    cost_gas_gwei = (base_fee * 1.05 + priority) / 1e9
    eth_quote = uni.get_spot_price()
    if eth_quote <= 0:
        raise ValueError("Uniswap spot price not available")
    return cost_gas_gwei, eth_quote


def _route_summary(opp: Optional[CurveRouteOpportunity]) -> str:
    return opp.route_summary if opp else ""


async def _eth_call_curve_router(
    w3: Web3,
    executor: CallbackCurveRouterExecutor,
    pr: CurveRouterProfitResult,
    contract_addr: str,
    from_addr: str,
) -> Optional[dict]:
    calldata = executor.build_calldata(pr)
    value = sum(leg.firm_quote.value for leg in pr.legs) + pr.coinbase_bribe_wei
    call_tx = {
        "from": Web3.to_checksum_address(from_addr),
        "to": Web3.to_checksum_address(contract_addr),
        "data": calldata,
        "value": value,
    }
    started = datetime.now()
    try:
        await asyncio.to_thread(w3.eth.call, call_tx, "latest")
        gas_estimate = await asyncio.to_thread(w3.eth.estimate_gas, call_tx)
        elapsed_ms = (datetime.now() - started).total_seconds() * 1000
        logger.info(
            "[ETH_CALL OK] legs=%d gas=%s elapsed=%.0fms net=%.4f minProfit=%.4f calldataBytes=%d",
            len(pr.legs),
            gas_estimate,
            elapsed_ms,
            pr.net_profit_quote,
            pr.min_profit_quote,
            (len(calldata) - 2) // 2,
        )
        return {
            "gas_estimate": int(gas_estimate),
            "elapsed_ms": elapsed_ms,
            "calldata_bytes": (len(calldata) - 2) // 2,
        }
    except Exception as exc:
        logger.warning("[ETH_CALL ERROR] %s", exc)
        return None


def _build_contexts(curve: Curve3PoolQuoter, args: argparse.Namespace) -> list[CurveDryRunContext]:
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

    contexts = [
        CurveDryRunContext(
            final_quote_symbol="USDT",
            final_pair_name="WETH/USDT",
            opposite_quote_symbol="USDC",
            final_quote_address=usdt["quote_address"],
            final_quote_decimals=usdt["quote_decimals"],
            native=native_usdt,
            opposite_native=native_usdc,
            same_uni=uni_usdt,
            opposite_uni=uni_usdc,
            detector=CallbackCurveRouterDetector(
                native_usdt,
                native_usdc,
                uni_usdt,
                uni_usdc,
                curve,
                "USDT",
                "USDC",
                chunk_size_weth=args.curve_chunk_size_weth,
                curve_table_points=args.curve_table_points,
            ),
            calculator=CallbackCurveRouterProfitCalculator(
                native_usdt,
                native_usdc,
                uni_usdt,
                uni_usdc,
                curve,
                usdt["quote_address"],
                usdt["quote_decimals"],
                "USDT",
                "USDC",
            ),
        ),
        CurveDryRunContext(
            final_quote_symbol="USDC",
            final_pair_name="WETH/USDC",
            opposite_quote_symbol="USDT",
            final_quote_address=usdc["quote_address"],
            final_quote_decimals=usdc["quote_decimals"],
            native=native_usdc,
            opposite_native=native_usdt,
            same_uni=uni_usdc,
            opposite_uni=uni_usdt,
            detector=CallbackCurveRouterDetector(
                native_usdc,
                native_usdt,
                uni_usdc,
                uni_usdt,
                curve,
                "USDC",
                "USDT",
                chunk_size_weth=args.curve_chunk_size_weth,
                curve_table_points=args.curve_table_points,
            ),
            calculator=CallbackCurveRouterProfitCalculator(
                native_usdc,
                native_usdt,
                uni_usdc,
                uni_usdt,
                curve,
                usdc["quote_address"],
                usdc["quote_decimals"],
                "USDC",
                "USDT",
            ),
        ),
    ]
    if args.final_quote:
        contexts = [ctx for ctx in contexts if ctx.final_quote_symbol == args.final_quote]
    return contexts


async def _initialize(contexts: list[CurveDryRunContext]) -> None:
    native_by_id = {}
    for ctx in contexts:
        native_by_id[id(ctx.native)] = ctx.native
        native_by_id[id(ctx.opposite_native)] = ctx.opposite_native
    natives = native_by_id.values()
    uni_by_id = {}
    for ctx in contexts:
        uni_by_id[id(ctx.same_uni)] = ctx.same_uni
        uni_by_id[id(ctx.opposite_uni)] = ctx.opposite_uni
    unis = uni_by_id.values()
    await asyncio.gather(
        *(native.update_orderbook() for native in natives),
        *(uni.initialize() for uni in unis),
    )
    for ctx in contexts:
        logger.info(
            "[INIT] final=%s same=%s opposite=%s",
            ctx.final_quote_symbol,
            " | ".join(f"{p['name']}={p['price']:.2f}" for p in ctx.same_uni.pool_summary()),
            " | ".join(f"{p['name']}={p['price']:.2f}" for p in ctx.opposite_uni.pool_summary()),
        )


async def _run(args: argparse.Namespace) -> int:
    log_path = _setup_logging(args.log_level)
    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
    curve = Curve3PoolQuoter(ETH_RPC_HTTP)
    contexts = _build_contexts(curve, args)

    logger.info("=" * 72)
    logger.info("CALLBACK CURVE ROUTER EXACT DRY RUN - no calldata, no eth_call, no submit")
    logger.info("  rpc              : %s", ETH_RPC_HTTP)
    logger.info("  log              : %s", log_path)
    logger.info("  finalQuote       : %s", args.final_quote or "all")
    logger.info("  taker            : %s", args.taker or "<missing; shadow only>")
    logger.info("  screenGasUnits   : %d", args.screen_gas_units)
    logger.info("  exactGasUnits    : %d", args.exact_gas_units)
    logger.info("  txGasLimit       : %d", args.tx_gas_limit)
    logger.info("  priorityFee      : %.3f gwei", args.priority_fee_gwei)
    logger.info("  curveSlippageBps : %d", args.curve_slippage_bps)
    logger.info("=" * 72)

    try:
        logger.info("Curve 3pool tokens: %s", await asyncio.to_thread(curve.verify_3pool_tokens))
        await _initialize(contexts)

        price_uni = contexts[0].same_uni
        gas_gwei, eth_quote = _gas_and_eth_price(w3, price_uni, args.priority_fee_gwei)
        screen_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=args.screen_gas_units,
        )
        exact_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_gwei,
            eth_quote,
            gas_units=args.exact_gas_units,
        )
        logger.info(
            "[GAS] costGasPrice=%.4fgwei eth≈%.2f screenCost=%.4f exactCost=%.4f",
            gas_gwei,
            eth_quote,
            screen_gas_cost,
            exact_gas_cost,
        )

        opportunities: list[tuple[CurveDryRunContext, CurveRouteOpportunity]] = []
        for ctx in contexts:
            opp = ctx.detector.find_best_candidate(screen_gas_cost)
            if opp is None:
                logger.info("[SHADOW] final=%s no candidate", ctx.final_quote_symbol)
                continue
            opportunities.append((ctx, opp))
            logger.info(
                "[SHADOW] final=%s size=%.4fW screenNet=%.4f %s nativeCost=%.4f "
                "sameOut=%.4f oppositeOut=%.4f curveOut=%.4f oppFrac=%.2f%% route=%s",
                ctx.final_quote_symbol,
                opp.size_weth,
                opp.estimated_profit_quote,
                ctx.final_quote_symbol,
                opp.native_cost_quote,
                opp.same_quote_revenue,
                opp.opposite_quote_revenue,
                opp.curve_converted_revenue,
                opp.opposite_fraction * 100,
                _route_summary(opp),
            )

        if not opportunities:
            return 0
        best_ctx, best_opp = max(opportunities, key=lambda item: item[1].estimated_profit_quote)
        logger.info(
            "[BEST SHADOW] final=%s size=%.4fW screenNet=%.4f route=%s",
            best_ctx.final_quote_symbol,
            best_opp.size_weth,
            best_opp.estimated_profit_quote,
            _route_summary(best_opp),
        )

        if not args.taker:
            logger.warning("Missing --taker/--contract; skipping Native firm quote exact evaluation.")
            return 0
        if not Web3.is_address(args.taker):
            raise ValueError(f"invalid taker address: {args.taker}")

        exact = await best_ctx.calculator.evaluate(
            best_opp,
            Web3.to_checksum_address(args.taker),
            gas_gwei,
            eth_quote,
            gas_units=args.exact_gas_units,
            min_live_profit_quote=args.min_live_profit_quote,
        )
        if exact is None:
            logger.warning("[EXACT] firm quote / exact reprice failed")
            return 1

        logger.info(
            "[EXACT] final=%s legs=%d nativeFinalIn=%.6f nativeOppIn=%.6f weth=%.8f "
            "sameOut=%.6f oppositeOut=%.6f sameProfit=%.6f oppositeProfit=%.6f "
            "curveOut=%.6f gross=%.4f gas=%.4f "
            "bribe=%.4f net=%.4f minProfit=%.4f profitable=%s deadline=%s",
            exact.final_quote_symbol,
            len(exact.legs),
            exact.native_amount_in_final_quote,
            exact.native_amount_in_opposite_quote,
            exact.native_amount_out_weth,
            exact.same_quote_out,
            exact.opposite_quote_out,
            exact.same_quote_profit,
            exact.opposite_quote_profit,
            exact.curve_converted_out,
            exact.gross_profit_quote,
            exact.gas_cost_quote,
            exact.coinbase_bribe_quote,
            exact.net_profit_quote,
            exact.min_profit_quote,
            exact.is_profitable,
            exact.deadline,
        )
        if exact.curve_quote:
            logger.info(
                "[CURVE EXACT] %.6f %s -> %.6f %s rate=%.9f",
                exact.curve_quote.amount_in,
                exact.curve_quote.token_in,
                exact.curve_quote.amount_out,
                exact.curve_quote.token_out,
                exact.curve_quote.rate,
            )
        for idx, leg in enumerate(exact.legs, start=1):
            logger.info(
                "  leg[%d] pool=%s quote=%s nativeIn=%.6f %s nativeOut=%.8fW "
                "uniOut=%.6f %s amountSpecified=%d router=%s",
                idx,
                leg.pool_name,
                leg.pool_quote_symbol,
                leg.native_amount_in_final_quote,
                leg.pool_quote_symbol,
                leg.native_amount_out_weth,
                leg.uni_amount_out_pool_quote,
                leg.pool_quote_symbol,
                leg.amount_specified_raw,
                leg.firm_quote.router,
            )

        if exact.same_quote_profit < 0 or exact.opposite_quote_profit < 0:
            logger.warning(
                "[SKIP ETH_CALL] route is not self-funding: sameProfit=%.6f %s "
                "oppositeProfit=%.6f %s. A callback leg would need pre-funded quote token.",
                exact.same_quote_profit,
                exact.final_quote_symbol,
                exact.opposite_quote_profit,
                exact.opposite_quote_symbol,
            )
            return 0

        fb = FlashbotsClient()
        executor = CallbackCurveRouterExecutor(
            fb,
            Web3.to_checksum_address(args.taker),
            curve_slippage_bps=args.curve_slippage_bps,
        )
        first_call = await _eth_call_curve_router(
            w3,
            executor,
            exact,
            Web3.to_checksum_address(args.taker),
            fb.account.address,
        )
        if first_call is None:
            return 1

        refined = best_ctx.calculator.reprice_existing(
            exact,
            gas_gwei,
            eth_quote,
            first_call["gas_estimate"] or args.tx_gas_limit,
            args.min_live_profit_quote,
        )
        logger.info(
            "[GAS_REFINE] estimateGas=%d gross=%.4f gas=%.4f bribe=%.4f net=%.4f minProfit=%.4f",
            first_call["gas_estimate"],
            refined.gross_profit_quote,
            refined.gas_cost_quote,
            refined.coinbase_bribe_quote,
            refined.net_profit_quote,
            refined.min_profit_quote,
        )
        final_call = await _eth_call_curve_router(
            w3,
            executor,
            refined,
            Web3.to_checksum_address(args.taker),
            fb.account.address,
        )
        if final_call is None:
            return 1

        tx = executor.build_tx(
            refined,
            gas_params=fb.get_gas_params(args.priority_fee_gwei),
            gas_limit=args.tx_gas_limit,
        )
        logger.info(
            "[TX READY] calldataBytes=%d valueWei=%d gasLimit=%d maxFeeGwei=%.4f priorityGwei=%.4f",
            (len(tx["data"]) - 2) // 2,
            tx["value"],
            tx["gas"],
            tx["maxFeePerGas"] / 1e9,
            tx["maxPriorityFeePerGas"] / 1e9,
        )
        return 0
    finally:
        native_by_id = {}
        for ctx in contexts:
            native_by_id[id(ctx.native)] = ctx.native
            native_by_id[id(ctx.opposite_native)] = ctx.opposite_native
        natives = native_by_id.values()
        await asyncio.gather(*(native.close() for native in natives), return_exceptions=True)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Exact dry-run for Curve router candidates")
    parser.add_argument("--final-quote", choices=["USDT", "USDC"], help="Optional final quote token to evaluate")
    parser.add_argument("--taker", "--contract", dest="taker", default=os.environ.get("CALLBACK_CURVE_ROUTER_ARBITRAGE_CONTRACT_ADDRESS", ""))
    parser.add_argument("--screen-gas-units", type=int, default=300_000)
    parser.add_argument("--exact-gas-units", type=int, default=650_000)
    parser.add_argument("--tx-gas-limit", type=int, default=1_100_000)
    parser.add_argument("--priority-fee-gwei", type=float, default=float(PRIORITY_FEE_GWEI))
    parser.add_argument("--min-live-profit-quote", type=float, default=float(os.environ.get("MIN_LIVE_PROFIT_QUOTE", "0.5")))
    parser.add_argument("--curve-slippage-bps", type=int, default=50)
    parser.add_argument("--curve-chunk-size-weth", type=float, default=0.01)
    parser.add_argument("--curve-table-points", type=int, default=96)
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
