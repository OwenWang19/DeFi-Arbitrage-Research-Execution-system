"""
flashloan_profit_calculator.py - Generic flash-loan profit confirmation.

This module mirrors optimizer.mev_calculator but removes WETH/USDT-only
assumptions. It works with one pair context at a time, e.g. WETH/USDT or
WETH/USDC, and uses UniswapV3Monitor.get_vwap() across that pair's pools.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from config.settings import (
    AAVE_FLASH_PREMIUM_BPS,
    FLASHLOAN_BRIBE_SHARE,
    FLASHLOAN_GAS_LIMIT,
    MAX_FIRM_QUOTE_AGE_MS,
    MIN_PROFIT_QUOTE,
    MIN_QUOTE_TTL_SECONDS,
    USDT_ADDRESS,
    USDT_DECIMALS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)


@dataclass
class FlashLoanProfitResult:
    pair_name: str
    quote_symbol: str
    quote_token: str
    quote_decimals: int
    direction: str
    size_weth: float

    native_amount_in: float
    native_amount_out: float
    native_effective_price: float

    uni_amount_in: float
    uni_amount_out: float
    uni_effective_price: float

    flash_loan_amount_quote: float
    flash_loan_amount_raw: int
    flash_premium_quote: float
    gas_cost_quote: float
    coinbase_bribe_quote: float
    coinbase_bribe_wei: int
    desired_net_profit_quote: float
    required_token_profit_quote: float

    gross_profit_quote: float
    net_profit_quote: float
    is_profitable: bool

    native_token_in: str
    min_amount_out_raw: int
    min_profit_raw: int
    weth_amount_raw: int
    firm_quote_expiry: int
    router: str

    uni_alloc_detail: Dict = field(default_factory=dict)


class FlashLoanProfitCalculator:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor: UniswapV3Monitor,
        pair_name: str = "WETH/USDT",
        quote_address: str = USDT_ADDRESS,
        quote_decimals: int = USDT_DECIMALS,
        quote_symbol: str = "USDT",
    ):
        self._native = native_client
        self._uni = uni_monitor
        self._pair_name = pair_name
        self._quote_address = quote_address
        self._quote_decimals = quote_decimals
        self._quote_symbol = quote_symbol

    @staticmethod
    def estimate_gas_cost_quote(
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int] = None,
    ) -> float:
        gas = FLASHLOAN_GAS_LIMIT if gas_units is None else max(0, int(gas_units))
        return gas * gas_price_gwei * 1e-9 * eth_price_quote

    async def evaluate(
        self,
        direction: str,
        size_weth: float,
        taker: str,
        gas_price_gwei: float,
        eth_price_quote: Optional[float] = None,
        gas_units: Optional[int] = None,
        desired_net_profit_quote: Optional[float] = None,
    ) -> Optional[Tuple[FlashLoanProfitResult, FirmQuote]]:
        try:
            token_in, token_out, amount_raw = self._direction_to_quote_params(direction, size_weth)
            fq = await self._native.get_firm_quote(token_in, token_out, amount_raw, taker)
        except Exception as e:
            logger.warning(f"Flash-loan firm quote fetch failed: {e}")
            return None

        if not self._firm_quote_is_fresh(fq):
            return None

        result = self.calculate_profit_exact(
            direction,
            fq,
            gas_price_gwei,
            eth_price_quote,
            gas_units=gas_units,
            desired_net_profit_quote=desired_net_profit_quote,
        )
        logger.info(
            f"FlashLoan [{result.pair_name} {result.direction}] "
            f"size={result.size_weth:.4f}W gross={result.gross_profit_quote:.2f} "
            f"premium={result.flash_premium_quote:.2f} gas={result.gas_cost_quote:.2f} "
            f"bribe={result.coinbase_bribe_quote:.2f} net={result.net_profit_quote:.2f} "
            f"{result.quote_symbol} profitable={result.is_profitable}"
        )
        return result, fq

    def calculate_profit_exact(
        self,
        direction: str,
        firm_quote: FirmQuote,
        gas_price_gwei: float,
        eth_price_quote: Optional[float] = None,
        gas_units: Optional[int] = None,
        desired_net_profit_quote: Optional[float] = None,
    ) -> FlashLoanProfitResult:
        if eth_price_quote is None:
            eth_price_quote = self._uni.get_spot_price()
        gas_cost = self.estimate_gas_cost_quote(gas_price_gwei, eth_price_quote, gas_units)
        desired_net = (
            float(MIN_PROFIT_QUOTE)
            if desired_net_profit_quote is None
            else float(desired_net_profit_quote)
        )

        if direction == "buy_native_sell_uni":
            return self._calc_buy_native_sell_uni(firm_quote, gas_cost, eth_price_quote, desired_net)
        if direction == "buy_uni_sell_native":
            return self._calc_buy_uni_sell_native(firm_quote, gas_cost, eth_price_quote, desired_net)
        raise ValueError(f"Unknown direction: {direction!r}")

    def _calc_buy_native_sell_uni(
        self,
        fq: FirmQuote,
        gas_cost_quote: float,
        eth_price_quote: float,
        desired_net_profit_quote: float,
    ) -> FlashLoanProfitResult:
        quote_to_native = fq.amount_in_human
        weth_from_native = fq.amount_out_human
        uni_result = self._uni.get_vwap(weth_from_native, "bid")
        if uni_result is None:
            return self._zero_result(
                "buy_native_sell_uni", fq, gas_cost_quote, desired_net_profit_quote
            )

        quote_from_uni = uni_result["total_usdt"]
        flash_amount_quote = quote_to_native
        flash_amount_raw = fq.amount_in_raw
        premium = flash_amount_quote * AAVE_FLASH_PREMIUM_BPS / 10_000
        gross = quote_from_uni - quote_to_native
        post_gas = gross - premium - gas_cost_quote
        bribe_quote, bribe_wei = self._bribe_from_post_gas_profit(post_gas, eth_price_quote)
        net = post_gas - bribe_quote

        expected_uni_raw = int(quote_from_uni * 10 ** self._quote_decimals)
        min_amount_out_raw = expected_uni_raw
        required_token_profit = gas_cost_quote + bribe_quote + max(0.0, desired_net_profit_quote)
        min_profit_raw = max(0, int(required_token_profit * 10 ** self._quote_decimals))

        return FlashLoanProfitResult(
            pair_name=self._pair_name,
            quote_symbol=self._quote_symbol,
            quote_token=self._quote_address,
            quote_decimals=self._quote_decimals,
            direction="buy_native_sell_uni",
            size_weth=weth_from_native,
            native_amount_in=quote_to_native,
            native_amount_out=weth_from_native,
            native_effective_price=quote_to_native / weth_from_native if weth_from_native > 0 else 0,
            uni_amount_in=weth_from_native,
            uni_amount_out=quote_from_uni,
            uni_effective_price=quote_from_uni / weth_from_native if weth_from_native > 0 else 0,
            flash_loan_amount_quote=flash_amount_quote,
            flash_loan_amount_raw=flash_amount_raw,
            flash_premium_quote=premium,
            gas_cost_quote=gas_cost_quote,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            desired_net_profit_quote=desired_net_profit_quote,
            required_token_profit_quote=required_token_profit,
            gross_profit_quote=gross,
            net_profit_quote=net,
            is_profitable=net >= desired_net_profit_quote,
            native_token_in=self._quote_address,
            min_amount_out_raw=min_amount_out_raw,
            min_profit_raw=min_profit_raw,
            weth_amount_raw=fq.amount_out_raw,
            firm_quote_expiry=fq.expiry,
            router=fq.router,
            uni_alloc_detail=uni_result.get("alloc_detail", {}),
        )

    def _calc_buy_uni_sell_native(
        self,
        fq: FirmQuote,
        gas_cost_quote: float,
        eth_price_quote: float,
        desired_net_profit_quote: float,
    ) -> FlashLoanProfitResult:
        weth_to_native = fq.amount_in_human
        quote_from_native = fq.amount_out_human
        uni_result = self._uni.get_vwap(weth_to_native, "ask")
        if uni_result is None:
            return self._zero_result(
                "buy_uni_sell_native", fq, gas_cost_quote, desired_net_profit_quote
            )

        quote_to_uni = uni_result["total_usdt"]
        flash_amount_quote = quote_to_uni
        flash_amount_raw = int(quote_to_uni * 10 ** self._quote_decimals)
        premium = flash_amount_quote * AAVE_FLASH_PREMIUM_BPS / 10_000
        gross = quote_from_native - quote_to_uni
        post_gas = gross - premium - gas_cost_quote
        bribe_quote, bribe_wei = self._bribe_from_post_gas_profit(post_gas, eth_price_quote)
        net = post_gas - bribe_quote
        required_token_profit = gas_cost_quote + bribe_quote + max(0.0, desired_net_profit_quote)
        min_profit_raw = max(0, int(required_token_profit * 10 ** self._quote_decimals))

        return FlashLoanProfitResult(
            pair_name=self._pair_name,
            quote_symbol=self._quote_symbol,
            quote_token=self._quote_address,
            quote_decimals=self._quote_decimals,
            direction="buy_uni_sell_native",
            size_weth=weth_to_native,
            native_amount_in=weth_to_native,
            native_amount_out=quote_from_native,
            native_effective_price=quote_from_native / weth_to_native if weth_to_native > 0 else 0,
            uni_amount_in=quote_to_uni,
            uni_amount_out=weth_to_native,
            uni_effective_price=quote_to_uni / weth_to_native if weth_to_native > 0 else 0,
            flash_loan_amount_quote=flash_amount_quote,
            flash_loan_amount_raw=flash_amount_raw,
            flash_premium_quote=premium,
            gas_cost_quote=gas_cost_quote,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            desired_net_profit_quote=desired_net_profit_quote,
            required_token_profit_quote=required_token_profit,
            gross_profit_quote=gross,
            net_profit_quote=net,
            is_profitable=net >= desired_net_profit_quote,
            native_token_in=WETH_ADDRESS,
            min_amount_out_raw=0,
            min_profit_raw=min_profit_raw,
            weth_amount_raw=fq.amount_in_raw,
            firm_quote_expiry=fq.expiry,
            router=fq.router,
            uni_alloc_detail=uni_result.get("alloc_detail", {}),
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

    @staticmethod
    def _bribe_from_post_gas_profit(post_gas_profit_quote: float, eth_price_quote: float) -> Tuple[float, int]:
        if post_gas_profit_quote <= 0 or eth_price_quote <= 0:
            return 0.0, 0
        bribe_quote = post_gas_profit_quote * float(FLASHLOAN_BRIBE_SHARE)
        bribe_wei = int((bribe_quote / eth_price_quote) * 10 ** WETH_DECIMALS)
        return bribe_quote, bribe_wei

    @staticmethod
    def _firm_quote_is_fresh(fq: FirmQuote) -> bool:
        now = time.time()
        age_ms = (now - fq.fetched_at) * 1000
        ttl_seconds = fq.expiry - int(now) if fq.expiry > 0 else 0
        if age_ms > MAX_FIRM_QUOTE_AGE_MS:
            logger.warning(f"Flash-loan firm quote too old: age={age_ms:.0f}ms")
            return False
        if fq.expiry > 0 and int(now) >= fq.expiry:
            logger.warning("Flash-loan firm quote expired")
            return False
        if fq.expiry > 0 and ttl_seconds < MIN_QUOTE_TTL_SECONDS:
            logger.warning(f"Flash-loan firm quote TTL too short: ttl={ttl_seconds}s")
            return False
        return True

    def _zero_result(
        self,
        direction: str,
        fq: FirmQuote,
        gas_cost_quote: float,
        desired_net_profit_quote: float,
    ) -> FlashLoanProfitResult:
        required_token_profit = gas_cost_quote + max(0.0, desired_net_profit_quote)
        return FlashLoanProfitResult(
            pair_name=self._pair_name,
            quote_symbol=self._quote_symbol,
            quote_token=self._quote_address,
            quote_decimals=self._quote_decimals,
            direction=direction,
            size_weth=0,
            native_amount_in=0,
            native_amount_out=0,
            native_effective_price=0,
            uni_amount_in=0,
            uni_amount_out=0,
            uni_effective_price=0,
            flash_loan_amount_quote=0,
            flash_loan_amount_raw=0,
            flash_premium_quote=0,
            gas_cost_quote=gas_cost_quote,
            coinbase_bribe_quote=0,
            coinbase_bribe_wei=0,
            desired_net_profit_quote=desired_net_profit_quote,
            required_token_profit_quote=required_token_profit,
            gross_profit_quote=0,
            net_profit_quote=-gas_cost_quote,
            is_profitable=False,
            native_token_in="",
            min_amount_out_raw=0,
            min_profit_raw=max(0, int(required_token_profit * 10 ** self._quote_decimals)),
            weth_amount_raw=0,
            firm_quote_expiry=fq.expiry,
            router=fq.router,
            uni_alloc_detail={},
        )
