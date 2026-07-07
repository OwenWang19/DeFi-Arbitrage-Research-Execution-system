"""
callback_router_profit_calculator.py - Exact profit sizing for router callback.

The first router contract supports buy_native_sell_uni_split only. Each Uniswap
leg is paired with its own Native firm quote because every Uniswap V3 pool.swap
triggers an independent callback.
"""

import logging
import time
from dataclasses import dataclass, replace
from typing import List, Optional, Tuple

from config.settings import (
    CALLBACK_BRIBE_SHARE,
    MAX_FIRM_QUOTE_AGE_MS,
    MIN_PROFIT_QUOTE,
    MIN_QUOTE_TTL_SECONDS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_profit_calculator import CallbackProfitCalculator
from optimizer.callback_router_detector import RouterOpportunity

logger = logging.getLogger(__name__)


@dataclass
class RouterLegProfit:
    pool_name: str
    pool_address: str
    zero_for_one: bool
    amount_specified_raw: int
    native_amount_in_quote: float
    native_amount_out_weth: float
    uni_amount_out_quote: float
    gross_profit_quote: float
    firm_quote: FirmQuote


@dataclass
class RouterProfitResult:
    direction: str
    quote_address: str
    quote_decimals: int
    quote_symbol: str
    size_weth: float
    legs: List[RouterLegProfit]
    native_amount_in_quote: float
    native_amount_out_weth: float
    uni_amount_out_quote: float
    gross_profit_quote: float
    gas_cost_quote: float
    coinbase_bribe_quote: float
    coinbase_bribe_wei: int
    min_profit_quote: float
    min_profit_raw: int
    net_profit_quote: float
    is_profitable: bool
    deadline: int


class CallbackRouterProfitCalculator:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor: UniswapV3Monitor,
        quote_address: str,
        quote_decimals: int,
        quote_symbol: str,
    ):
        self._native = native_client
        self._uni = uni_monitor
        self._quote_address = quote_address
        self._quote_decimals = quote_decimals
        self._quote_symbol = quote_symbol

    async def evaluate(
        self,
        opportunity: RouterOpportunity,
        taker: str,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int] = None,
        min_live_profit_quote: Optional[float] = None,
    ) -> Optional[RouterProfitResult]:
        if opportunity.direction != "buy_native_sell_uni_split":
            raise ValueError(f"Unsupported router direction: {opportunity.direction!r}")

        gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_price_gwei,
            eth_price_quote,
            gas_units,
        )

        legs: List[RouterLegProfit] = []
        try:
            for leg in opportunity.legs:
                if leg.size_weth <= 0:
                    continue
                leg_result = await self._evaluate_leg(leg, taker)
                legs.append(leg_result)
        except Exception as exc:
            logger.warning("Router firm quote / leg profit evaluation failed: %s", exc)
            return None

        if not legs:
            return None

        native_in = sum(leg.native_amount_in_quote for leg in legs)
        native_out = sum(leg.native_amount_out_weth for leg in legs)
        uni_out = sum(leg.uni_amount_out_quote for leg in legs)
        gross_profit = uni_out - native_in
        post_gas_profit = gross_profit - gas_cost
        bribe_quote, bribe_wei = self._bribe_from_post_gas_profit(
            post_gas_profit,
            eth_price_quote,
        )
        net_profit = post_gas_profit - bribe_quote
        min_live = float(MIN_PROFIT_QUOTE) if min_live_profit_quote is None else min_live_profit_quote
        min_profit_quote = max(0.0, gas_cost + bribe_quote + min_live)
        min_profit_raw = int(min_profit_quote * 10 ** self._quote_decimals)
        deadline = min((leg.firm_quote.expiry for leg in legs if leg.firm_quote.expiry > 0), default=0)

        return RouterProfitResult(
            direction=opportunity.direction,
            quote_address=self._quote_address,
            quote_decimals=self._quote_decimals,
            quote_symbol=self._quote_symbol,
            size_weth=native_out,
            legs=legs,
            native_amount_in_quote=native_in,
            native_amount_out_weth=native_out,
            uni_amount_out_quote=uni_out,
            gross_profit_quote=gross_profit,
            gas_cost_quote=gas_cost,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            min_profit_quote=min_profit_quote,
            min_profit_raw=min_profit_raw,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= min_live,
            deadline=deadline,
        )

    def reprice_existing(
        self,
        result: RouterProfitResult,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: Optional[float] = None,
    ) -> RouterProfitResult:
        """Recompute gas/bribe/minProfit without changing firm quotes or legs."""
        gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_price_gwei,
            eth_price_quote,
            gas_units,
        )
        post_gas_profit = result.gross_profit_quote - gas_cost
        bribe_quote, bribe_wei = self._bribe_from_post_gas_profit(
            post_gas_profit,
            eth_price_quote,
        )
        net_profit = post_gas_profit - bribe_quote
        min_live = float(MIN_PROFIT_QUOTE) if min_live_profit_quote is None else min_live_profit_quote
        min_profit_quote = max(0.0, gas_cost + bribe_quote + min_live)
        min_profit_raw = int(min_profit_quote * 10 ** self._quote_decimals)
        return replace(
            result,
            gas_cost_quote=gas_cost,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            min_profit_quote=min_profit_quote,
            min_profit_raw=min_profit_raw,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= min_live,
        )

    async def _evaluate_leg(
        self,
        leg,
        taker: str,
    ) -> RouterLegProfit:
        native_result = self._native.get_vwap(leg.size_weth, "ask")
        if native_result is None:
            raise ValueError(f"Native orderbook cannot fill leg {leg.size_weth} WETH")

        quote_amount_raw = int(native_result["total_usdt"] * 10 ** self._quote_decimals)
        fq = await self._native.get_firm_quote(
            self._quote_address,
            WETH_ADDRESS,
            quote_amount_raw,
            taker,
        )
        self._validate_firm_quote(fq)

        uni_result = self._uni.get_vwap_for_pool(
            leg.pool_name,
            fq.amount_out_human,
            "bid",
        )
        if uni_result is None:
            raise ValueError(f"Uniswap pool cannot fill leg {leg.pool_name} {fq.amount_out_human} WETH")

        token0_is_weth = bool(uni_result["token0_is_weth"])
        zero_for_one = token0_is_weth
        uni_out = uni_result["total_usdt"]
        gross = uni_out - fq.amount_in_human

        return RouterLegProfit(
            pool_name=uni_result["pool_name"],
            pool_address=uni_result["pool_address"],
            zero_for_one=zero_for_one,
            amount_specified_raw=fq.amount_out_raw,
            native_amount_in_quote=fq.amount_in_human,
            native_amount_out_weth=fq.amount_out_human,
            uni_amount_out_quote=uni_out,
            gross_profit_quote=gross,
            firm_quote=fq,
        )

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
