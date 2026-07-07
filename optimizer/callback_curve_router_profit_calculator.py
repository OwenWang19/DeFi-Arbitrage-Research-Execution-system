"""
callback_curve_router_profit_calculator.py - Exact quote-side pricing for Curve routes.

This module does not build calldata and does not submit transactions. It takes a
shadow CurveRouteOpportunity, fetches per-leg Native firm quotes using the future
executor/taker address, reprices Uniswap output with the actual WETH received,
then converts opposite quote token through Curve 3pool.
"""

import logging
import time
from dataclasses import dataclass, replace
from typing import Optional, Tuple

from config.settings import (
    CALLBACK_BRIBE_SHARE,
    MAX_FIRM_QUOTE_AGE_MS,
    MIN_PROFIT_QUOTE,
    MIN_QUOTE_TTL_SECONDS,
    USDC_ADDRESS,
    USDC_DECIMALS,
    USDT_ADDRESS,
    USDT_DECIMALS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.curve_3pool import Curve3PoolQuoter, CurveQuote
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_curve_router_detector import CurveRouteOpportunity
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import RouterLeg

logger = logging.getLogger(__name__)


@dataclass
class CurveRouterLegProfit:
    pool_name: str
    pool_address: str
    pool_quote_symbol: str
    pool_quote_is_final: bool
    zero_for_one: bool
    amount_specified_raw: int
    native_amount_in_final_quote: float
    native_amount_out_weth: float
    uni_amount_out_pool_quote: float
    firm_quote: FirmQuote


@dataclass
class CurveRouterProfitResult:
    final_quote_address: str
    final_quote_decimals: int
    final_quote_symbol: str
    opposite_quote_symbol: str
    size_weth: float
    legs: list[CurveRouterLegProfit]
    native_amount_in_final_quote: float
    native_amount_in_opposite_quote: float
    native_amount_out_weth: float
    same_quote_out: float
    opposite_quote_out: float
    same_quote_profit: float
    opposite_quote_profit: float
    curve_converted_out: float
    total_revenue_final_quote: float
    gross_profit_quote: float
    gas_cost_quote: float
    coinbase_bribe_quote: float
    coinbase_bribe_wei: int
    min_profit_quote: float
    min_profit_raw: int
    net_profit_quote: float
    is_profitable: bool
    curve_quote: Optional[CurveQuote]
    deadline: int


class CallbackCurveRouterProfitCalculator:
    def __init__(
        self,
        final_native_client: NativeRFQClient,
        opposite_native_client: NativeRFQClient,
        same_quote_uni: UniswapV3Monitor,
        opposite_quote_uni: UniswapV3Monitor,
        curve: Curve3PoolQuoter,
        final_quote_address: str,
        final_quote_decimals: int,
        final_quote_symbol: str,
        opposite_quote_symbol: str,
    ):
        self._final_native = final_native_client
        self._opposite_native = opposite_native_client
        self._same_uni = same_quote_uni
        self._opposite_uni = opposite_quote_uni
        self._curve = curve
        self._final_quote_address = final_quote_address
        self._final_quote_decimals = final_quote_decimals
        self._final_quote_symbol = final_quote_symbol.upper()
        self._opposite_quote_symbol = opposite_quote_symbol.upper()
        self._opposite_quote_address = self._token_address(self._opposite_quote_symbol)
        self._opposite_quote_decimals = self._token_decimals(self._opposite_quote_symbol)

    async def evaluate(
        self,
        opportunity: CurveRouteOpportunity,
        taker: str,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: Optional[float] = None,
    ) -> Optional[CurveRouterProfitResult]:
        gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_price_gwei,
            eth_price_quote,
            gas_units,
        )

        legs: list[CurveRouterLegProfit] = []
        try:
            for leg in opportunity.same_legs:
                if leg.size_weth <= 0:
                    continue
                legs.append(
                    await self._evaluate_leg(
                        leg,
                        self._same_uni,
                        pool_quote_symbol=self._final_quote_symbol,
                        pool_quote_is_final=True,
                        taker=taker,
                    )
                )
            for leg in opportunity.opposite_legs:
                if leg.size_weth <= 0:
                    continue
                legs.append(
                    await self._evaluate_leg(
                        leg,
                        self._opposite_uni,
                        pool_quote_symbol=self._opposite_quote_symbol,
                        pool_quote_is_final=False,
                        taker=taker,
                    )
                )
        except Exception as exc:
            logger.warning("Curve router exact evaluation failed: %s", exc)
            return None

        if not legs:
            return None

        native_in_final = sum(
            leg.native_amount_in_final_quote
            for leg in legs
            if leg.pool_quote_is_final
        )
        native_in_opposite = sum(
            leg.native_amount_in_final_quote
            for leg in legs
            if not leg.pool_quote_is_final
        )
        native_out_weth = sum(leg.native_amount_out_weth for leg in legs)
        same_out = sum(
            leg.uni_amount_out_pool_quote
            for leg in legs
            if leg.pool_quote_is_final
        )
        opposite_out = sum(
            leg.uni_amount_out_pool_quote
            for leg in legs
            if not leg.pool_quote_is_final
        )
        same_profit = same_out - native_in_final
        opposite_profit = opposite_out - native_in_opposite
        curve_quote = None
        curve_out = 0.0
        if opposite_profit > 0:
            curve_quote = self._curve.quote(
                self._opposite_quote_symbol,
                self._final_quote_symbol,
                opposite_profit,
            )
            if curve_quote is None:
                return None
            curve_out = curve_quote.amount_out

        total_revenue = same_profit + curve_out
        gross_profit = total_revenue
        return self._build_result(
            legs=legs,
            native_in_final=native_in_final,
            native_in_opposite=native_in_opposite,
            native_out_weth=native_out_weth,
            same_out=same_out,
            opposite_out=opposite_out,
            same_profit=same_profit,
            opposite_profit=opposite_profit,
            curve_out=curve_out,
            total_revenue=total_revenue,
            gross_profit=gross_profit,
            gas_cost=gas_cost,
            eth_price_quote=eth_price_quote,
            min_live_profit_quote=min_live_profit_quote,
            curve_quote=curve_quote,
        )

    def reprice_existing(
        self,
        result: CurveRouterProfitResult,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: Optional[float] = None,
    ) -> CurveRouterProfitResult:
        gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_price_gwei,
            eth_price_quote,
            gas_units,
        )
        rebuilt = self._build_result(
            legs=result.legs,
            native_in_final=result.native_amount_in_final_quote,
            native_in_opposite=result.native_amount_in_opposite_quote,
            native_out_weth=result.native_amount_out_weth,
            same_out=result.same_quote_out,
            opposite_out=result.opposite_quote_out,
            same_profit=result.same_quote_profit,
            opposite_profit=result.opposite_quote_profit,
            curve_out=result.curve_converted_out,
            total_revenue=result.total_revenue_final_quote,
            gross_profit=result.gross_profit_quote,
            gas_cost=gas_cost,
            eth_price_quote=eth_price_quote,
            min_live_profit_quote=min_live_profit_quote,
            curve_quote=result.curve_quote,
        )
        return replace(result, **rebuilt.__dict__)

    async def _evaluate_leg(
        self,
        leg: RouterLeg,
        uni: UniswapV3Monitor,
        pool_quote_symbol: str,
        pool_quote_is_final: bool,
        taker: str,
    ) -> CurveRouterLegProfit:
        native = self._final_native if pool_quote_is_final else self._opposite_native
        quote_address = self._final_quote_address if pool_quote_is_final else self._opposite_quote_address
        quote_decimals = self._final_quote_decimals if pool_quote_is_final else self._opposite_quote_decimals
        native_result = native.get_vwap(leg.size_weth, "ask")
        if native_result is None:
            raise ValueError(f"Native cannot fill {leg.size_weth:.8f} WETH")

        quote_amount_raw = int(native_result["total_usdt"] * 10 ** quote_decimals)
        fq = await native.get_firm_quote(
            quote_address,
            WETH_ADDRESS,
            quote_amount_raw,
            taker,
        )
        self._validate_firm_quote(fq)

        uni_result = uni.get_vwap_for_pool(
            leg.pool_name,
            fq.amount_out_human,
            "bid",
        )
        if uni_result is None:
            raise ValueError(
                f"Uniswap pool cannot fill {leg.pool_name} {fq.amount_out_human:.8f} WETH"
            )

        token0_is_weth = bool(uni_result["token0_is_weth"])
        return CurveRouterLegProfit(
            pool_name=uni_result["pool_name"],
            pool_address=uni_result["pool_address"],
            pool_quote_symbol=pool_quote_symbol,
            pool_quote_is_final=pool_quote_is_final,
            zero_for_one=token0_is_weth,
            amount_specified_raw=fq.amount_out_raw,
            native_amount_in_final_quote=fq.amount_in_human,
            native_amount_out_weth=fq.amount_out_human,
            uni_amount_out_pool_quote=float(uni_result["total_usdt"]),
            firm_quote=fq,
        )

    def _build_result(
        self,
        legs: list[CurveRouterLegProfit],
        native_in_final: float,
        native_in_opposite: float,
        native_out_weth: float,
        same_out: float,
        opposite_out: float,
        same_profit: float,
        opposite_profit: float,
        curve_out: float,
        total_revenue: float,
        gross_profit: float,
        gas_cost: float,
        eth_price_quote: float,
        min_live_profit_quote: Optional[float],
        curve_quote: Optional[CurveQuote],
    ) -> CurveRouterProfitResult:
        post_gas_profit = gross_profit - gas_cost
        bribe_quote, bribe_wei = self._bribe_from_post_gas_profit(post_gas_profit, eth_price_quote)
        net_profit = post_gas_profit - bribe_quote
        min_live = float(MIN_PROFIT_QUOTE) if min_live_profit_quote is None else min_live_profit_quote
        min_profit_quote = max(0.0, gas_cost + bribe_quote + min_live)
        min_profit_raw = int(min_profit_quote * 10 ** self._final_quote_decimals)
        deadline = min((leg.firm_quote.expiry for leg in legs if leg.firm_quote.expiry > 0), default=0)
        return CurveRouterProfitResult(
            final_quote_address=self._final_quote_address,
            final_quote_decimals=self._final_quote_decimals,
            final_quote_symbol=self._final_quote_symbol,
            opposite_quote_symbol=self._opposite_quote_symbol,
            size_weth=native_out_weth,
            legs=legs,
            native_amount_in_final_quote=native_in_final,
            native_amount_in_opposite_quote=native_in_opposite,
            native_amount_out_weth=native_out_weth,
            same_quote_out=same_out,
            opposite_quote_out=opposite_out,
            same_quote_profit=same_profit,
            opposite_quote_profit=opposite_profit,
            curve_converted_out=curve_out,
            total_revenue_final_quote=total_revenue,
            gross_profit_quote=gross_profit,
            gas_cost_quote=gas_cost,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            min_profit_quote=min_profit_quote,
            min_profit_raw=min_profit_raw,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= min_live,
            curve_quote=curve_quote,
            deadline=deadline,
        )

    @staticmethod
    def _token_address(symbol: str) -> str:
        if symbol == "USDC":
            return USDC_ADDRESS
        if symbol == "USDT":
            return USDT_ADDRESS
        raise ValueError(f"unsupported quote token: {symbol}")

    @staticmethod
    def _token_decimals(symbol: str) -> int:
        if symbol == "USDC":
            return USDC_DECIMALS
        if symbol == "USDT":
            return USDT_DECIMALS
        raise ValueError(f"unsupported quote token: {symbol}")

    @staticmethod
    def _validate_firm_quote(fq: FirmQuote) -> None:
        now = time.time()
        age_ms = (now - fq.fetched_at) * 1000
        ttl_seconds = fq.expiry - int(now) if fq.expiry > 0 else 0
        if age_ms > MAX_FIRM_QUOTE_AGE_MS:
            raise ValueError(f"firm quote too old: age={age_ms:.0f}ms")
        if fq.expiry > 0 and int(now) >= fq.expiry:
            raise ValueError("firm quote expired")
        if fq.expiry > 0 and ttl_seconds < MIN_QUOTE_TTL_SECONDS:
            raise ValueError(f"firm quote TTL too short: ttl={ttl_seconds}s")

    @staticmethod
    def _bribe_from_post_gas_profit(
        post_gas_profit_quote: float,
        eth_price_quote: float,
    ) -> Tuple[float, int]:
        if post_gas_profit_quote <= 0 or eth_price_quote <= 0:
            return 0.0, 0
        bribe_quote = post_gas_profit_quote * float(CALLBACK_BRIBE_SHARE)
        bribe_wei = int((bribe_quote / eth_price_quote) * 10 ** WETH_DECIMALS)
        return bribe_quote, bribe_wei
