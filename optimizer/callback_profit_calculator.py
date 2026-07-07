"""
callback_profit_calculator.py - Exact single-pool callback profit confirmation.

This module mirrors MEVCalculator but removes the Aave flash-loan premium and
uses one selected Uniswap V3 pool instead of three-pool splitting.
"""

import logging
import time
from dataclasses import dataclass
from typing import Optional, Tuple

from config.settings import (
    CALLBACK_GAS_LIMIT,
    CALLBACK_BRIBE_SHARE,
    MIN_PROFIT_QUOTE,
    MAX_FIRM_QUOTE_AGE_MS,
    MIN_QUOTE_TTL_SECONDS,
    WETH_ADDRESS,
    WETH_DECIMALS,
    USDT_ADDRESS,
    USDT_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import CallbackOpportunity

logger = logging.getLogger(__name__)


@dataclass
class CallbackProfitResult:
    direction: str
    pool_name: str
    pool_address: str
    size_weth: float

    native_amount_in: float
    native_amount_out: float
    native_effective_price: float

    uni_amount_in: float
    uni_amount_out: float
    uni_effective_price: float

    zero_for_one: bool
    amount_specified_raw: int
    native_token_in: str
    profit_token: str
    min_profit_raw: int
    coinbase_bribe_quote: float
    coinbase_bribe_wei: int

    gas_cost_quote: float
    gross_profit_quote: float
    net_profit_quote: float
    is_profitable: bool

    firm_quote_expiry: int
    router: str


class CallbackProfitCalculator:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor: UniswapV3Monitor,
        quote_address: str = USDT_ADDRESS,
        quote_decimals: int = USDT_DECIMALS,
        quote_symbol: str = "USDT",
    ):
        self._native = native_client
        self._uni = uni_monitor
        self._quote_address = quote_address
        self._quote_decimals = quote_decimals
        self._quote_symbol = quote_symbol

    @staticmethod
    def estimate_gas_cost_quote(
        gas_price_gwei: float,
        eth_price_usdt: float,
        gas_units: Optional[int] = None,
    ) -> float:
        gas = CALLBACK_GAS_LIMIT if gas_units is None else max(0, int(gas_units))
        gas_eth = gas * gas_price_gwei * 1e-9
        return gas_eth * eth_price_usdt

    async def evaluate(
        self,
        opportunity: CallbackOpportunity,
        taker: str,
        gas_price_gwei: float,
        eth_price_usdt: Optional[float] = None,
        gas_units: Optional[int] = None,
    ) -> Optional[Tuple[CallbackProfitResult, FirmQuote]]:
        try:
            token_in, token_out, amount_raw = self._direction_to_quote_params(
                opportunity.direction,
                opportunity.size_weth,
            )
            fq = await self._native.get_firm_quote(token_in, token_out, amount_raw, taker)
        except Exception as e:
            logger.warning(f"Callback firm quote fetch failed: {e}")
            return None

        now = time.time()
        age_ms = (now - fq.fetched_at) * 1000
        ttl_seconds = fq.expiry - int(now) if fq.expiry > 0 else 0
        if age_ms > MAX_FIRM_QUOTE_AGE_MS:
            logger.warning(f"Callback firm quote too old: age={age_ms:.0f}ms")
            return None
        if fq.expiry > 0 and int(now) >= fq.expiry:
            logger.warning("Callback firm quote expired")
            return None
        if fq.expiry > 0 and ttl_seconds < MIN_QUOTE_TTL_SECONDS:
            logger.warning(f"Callback firm quote TTL too short: ttl={ttl_seconds}s")
            return None

        result = self.calculate_profit_exact(
            opportunity.direction,
            opportunity.pool_name,
            fq,
            gas_price_gwei,
            eth_price_usdt,
            gas_units=gas_units,
        )
        logger.info(
            f"Callback [{result.direction}] pool={result.pool_name} "
            f"size={result.size_weth:.4f}W gross=${result.gross_profit_quote:.2f} "
            f"net=${result.net_profit_quote:.2f} profitable={result.is_profitable}"
        )
        return result, fq

    def calculate_profit_exact(
        self,
        direction: str,
        pool_name_or_address: str,
        firm_quote: FirmQuote,
        gas_price_gwei: float,
        eth_price_usdt: Optional[float] = None,
        gas_units: Optional[int] = None,
    ) -> CallbackProfitResult:
        if eth_price_usdt is None:
            eth_price_usdt = self._uni.get_spot_price()
        gas_cost = self.estimate_gas_cost_quote(gas_price_gwei, eth_price_usdt, gas_units)

        if direction == "buy_native_sell_uni":
            return self._calc_buy_native_sell_uni(pool_name_or_address, firm_quote, gas_cost, eth_price_usdt)
        if direction == "buy_uni_sell_native":
            return self._calc_buy_uni_sell_native(pool_name_or_address, firm_quote, gas_cost, eth_price_usdt)
        raise ValueError(f"Unknown direction: {direction!r}")

    @staticmethod
    def _bribe_from_post_gas_profit(post_gas_profit_quote: float, eth_price_usdt: float) -> Tuple[float, int]:
        if post_gas_profit_quote <= 0 or eth_price_usdt <= 0:
            return 0.0, 0
        bribe_usdt = post_gas_profit_quote * float(CALLBACK_BRIBE_SHARE)
        bribe_wei = int((bribe_usdt / eth_price_usdt) * 10 ** WETH_DECIMALS)
        return bribe_usdt, bribe_wei

    def _calc_buy_native_sell_uni(
        self,
        pool_name_or_address: str,
        fq: FirmQuote,
        gas_cost_quote: float,
        eth_price_usdt: float,
    ) -> CallbackProfitResult:
        usdt_to_native = fq.amount_in_human
        weth_from_native = fq.amount_out_human

        uni_result = self._uni.get_vwap_for_pool(pool_name_or_address, weth_from_native, "bid")
        if uni_result is None:
            return self._zero_result("buy_native_sell_uni", pool_name_or_address, fq, gas_cost_quote)

        usdt_from_uni = uni_result["total_usdt"]
        gross_profit = usdt_from_uni - usdt_to_native
        post_gas_profit = gross_profit - gas_cost_quote
        bribe_usdt, bribe_wei = self._bribe_from_post_gas_profit(post_gas_profit, eth_price_usdt)
        net_profit = post_gas_profit - bribe_usdt

        token0_is_weth = bool(uni_result["token0_is_weth"])
        zero_for_one = token0_is_weth
        amount_specified_raw = fq.amount_out_raw
        min_profit_raw = max(0, int(net_profit * 10 ** self._quote_decimals))

        return CallbackProfitResult(
            direction="buy_native_sell_uni",
            pool_name=uni_result["pool_name"],
            pool_address=uni_result["pool_address"],
            size_weth=weth_from_native,
            native_amount_in=usdt_to_native,
            native_amount_out=weth_from_native,
            native_effective_price=usdt_to_native / weth_from_native if weth_from_native > 0 else 0,
            uni_amount_in=weth_from_native,
            uni_amount_out=usdt_from_uni,
            uni_effective_price=usdt_from_uni / weth_from_native if weth_from_native > 0 else 0,
            zero_for_one=zero_for_one,
            amount_specified_raw=amount_specified_raw,
            native_token_in=self._quote_address,
            profit_token=self._quote_address,
            min_profit_raw=min_profit_raw,
            coinbase_bribe_quote=bribe_usdt,
            coinbase_bribe_wei=bribe_wei,
            gas_cost_quote=gas_cost_quote,
            gross_profit_quote=gross_profit,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= float(MIN_PROFIT_QUOTE),
            firm_quote_expiry=fq.expiry,
            router=fq.router,
        )

    def _calc_buy_uni_sell_native(
        self,
        pool_name_or_address: str,
        fq: FirmQuote,
        gas_cost_quote: float,
        eth_price_usdt: float,
    ) -> CallbackProfitResult:
        weth_to_native = fq.amount_in_human
        usdt_from_native = fq.amount_out_human

        uni_result = self._uni.get_vwap_for_pool(pool_name_or_address, weth_to_native, "ask")
        if uni_result is None:
            return self._zero_result("buy_uni_sell_native", pool_name_or_address, fq, gas_cost_quote)

        usdt_to_uni = uni_result["total_usdt"]
        gross_profit = usdt_from_native - usdt_to_uni
        post_gas_profit = gross_profit - gas_cost_quote
        bribe_usdt, bribe_wei = self._bribe_from_post_gas_profit(post_gas_profit, eth_price_usdt)
        net_profit = post_gas_profit - bribe_usdt

        token0_is_weth = bool(uni_result["token0_is_weth"])
        zero_for_one = not token0_is_weth
        # Use exact-output on Uniswap so the pool sends exactly the WETH amount
        # that Native's firm quote expects as input.
        amount_specified_raw = -fq.amount_in_raw
        min_profit_raw = max(0, int(net_profit * 10 ** self._quote_decimals))

        return CallbackProfitResult(
            direction="buy_uni_sell_native",
            pool_name=uni_result["pool_name"],
            pool_address=uni_result["pool_address"],
            size_weth=weth_to_native,
            native_amount_in=weth_to_native,
            native_amount_out=usdt_from_native,
            native_effective_price=usdt_from_native / weth_to_native if weth_to_native > 0 else 0,
            uni_amount_in=usdt_to_uni,
            uni_amount_out=weth_to_native,
            uni_effective_price=usdt_to_uni / weth_to_native if weth_to_native > 0 else 0,
            zero_for_one=zero_for_one,
            amount_specified_raw=amount_specified_raw,
            native_token_in=WETH_ADDRESS,
            profit_token=self._quote_address,
            min_profit_raw=min_profit_raw,
            coinbase_bribe_quote=bribe_usdt,
            coinbase_bribe_wei=bribe_wei,
            gas_cost_quote=gas_cost_quote,
            gross_profit_quote=gross_profit,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= float(MIN_PROFIT_QUOTE),
            firm_quote_expiry=fq.expiry,
            router=fq.router,
        )

    def _direction_to_quote_params(self, direction: str, size_weth: float) -> Tuple[str, str, int]:
        if direction == "buy_native_sell_uni":
            native_result = self._native.get_vwap(size_weth, "ask")
            if native_result is None:
                raise ValueError(f"Native orderbook cannot fill {size_weth} WETH ask")
            quote_amount_raw = int(native_result["total_usdt"] * 10 ** self._quote_decimals)
            return self._quote_address, WETH_ADDRESS, quote_amount_raw

        if direction == "buy_uni_sell_native":
            weth_raw = int(size_weth * 10 ** WETH_DECIMALS)
            return WETH_ADDRESS, self._quote_address, weth_raw

        raise ValueError(f"Unknown direction: {direction!r}")

    def _zero_result(
        self,
        direction: str,
        pool_name_or_address: str,
        fq: FirmQuote,
        gas_cost_quote: float,
    ) -> CallbackProfitResult:
        return CallbackProfitResult(
            direction=direction,
            pool_name=pool_name_or_address,
            pool_address="",
            size_weth=0,
            native_amount_in=0,
            native_amount_out=0,
            native_effective_price=0,
            uni_amount_in=0,
            uni_amount_out=0,
            uni_effective_price=0,
            zero_for_one=False,
            amount_specified_raw=0,
            native_token_in="",
            profit_token=self._quote_address,
            min_profit_raw=0,
            coinbase_bribe_quote=0,
            coinbase_bribe_wei=0,
            gas_cost_quote=gas_cost_quote,
            gross_profit_quote=0,
            net_profit_quote=0,
            is_profitable=False,
            firm_quote_expiry=fq.expiry,
            router=fq.router,
        )
