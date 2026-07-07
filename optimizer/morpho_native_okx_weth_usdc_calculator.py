"""
morpho_native_okx_weth_usdc_calculator.py

Dedicated Morpho Blue + Native + OKX WETH/USDC strategy math.

Path A:
  borrow WETH -> Native WETH to USDC -> OKX USDC to WETH -> repay WETH.

Path B:
  borrow USDC -> Native USDC to WETH -> OKX WETH to USDC -> repay USDC.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Optional

from config.settings import (
    MORPHO_NATIVE_OKX_BRIBE_SHARE,
    MORPHO_NATIVE_OKX_GAS_LIMIT,
    USDC_ADDRESS,
    USDC_DECIMALS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.okx_client import OKXClient, OKXSwap
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)

DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX = "borrow_weth_sell_native_buy_okx"
DIR_BORROW_USDC_BUY_NATIVE_SELL_OKX = "borrow_usdc_buy_native_sell_okx"
MULTIPLIERS = [1, 1.1, 1.25, 1.5, 1.75, 2, 2.25]


@dataclass
class MorphoNativeOkxBase:
    direction: str
    base_size_weth: float
    base_size_usdc: float
    estimated_profit: float
    profit_symbol: str
    native_vwap: float
    uni_vwap: float


@dataclass
class MorphoNativeOkxResult:
    direction: str
    flash_token: str
    flash_amount_raw: int
    flash_amount_human: float
    profit_token: str
    profit_symbol: str
    profit_decimals: int
    gross_profit_raw: int
    gross_profit: float
    gas_cost_profit: float
    coinbase_bribe_profit: float
    coinbase_bribe_wei: int
    net_profit: float
    min_profit_raw: int
    min_okx_amount_out_raw: int
    desired_net_profit: float
    native_firm_quote: FirmQuote
    okx_swap: OKXSwap
    metadata: dict = field(default_factory=dict)

    @property
    def is_profitable(self) -> bool:
        return self.net_profit >= self.desired_net_profit


class MorphoNativeOkxWethUsdcCalculator:
    def __init__(
        self,
        native: NativeRFQClient,
        uni: UniswapV3Monitor,
        okx: OKXClient,
        taker: str,
    ):
        self.native = native
        self.uni = uni
        self.okx = okx
        self.taker = taker

    @staticmethod
    def estimate_gas_cost_token(
        gas_price_gwei: float,
        gas_units: Optional[int],
        profit_symbol: str,
        eth_price_usdc: float,
    ) -> float:
        gas = MORPHO_NATIVE_OKX_GAS_LIMIT if gas_units is None else max(0, int(gas_units))
        gas_eth = gas * gas_price_gwei * 1e-9
        if profit_symbol.upper() == "WETH":
            return gas_eth
        return gas_eth * eth_price_usdc

    def find_base_candidates(
        self,
        gas_price_gwei: float,
        eth_price_usdc: float,
        max_weth: float = 25.0,
        step_weth: float = 0.25,
    ) -> list[MorphoNativeOkxBase]:
        candidates: list[MorphoNativeOkxBase] = []
        sell_native = self._best_borrow_weth_base(gas_price_gwei, eth_price_usdc, max_weth, step_weth)
        if sell_native is not None:
            candidates.append(sell_native)
        buy_native = self._best_borrow_usdc_base(gas_price_gwei, eth_price_usdc, max_weth, step_weth)
        if buy_native is not None:
            candidates.append(buy_native)
        return candidates

    async def evaluate_multiplier(
        self,
        base: MorphoNativeOkxBase,
        multiplier: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit: float,
        gas_units: Optional[int] = None,
        okx_slippage_bps: int = 50,
    ) -> Optional[MorphoNativeOkxResult]:
        if base.direction == DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX:
            weth_amount = base.base_size_weth * multiplier
            return await self._evaluate_borrow_weth(
                weth_amount,
                gas_price_gwei,
                eth_price_usdc,
                desired_net_profit,
                gas_units,
                okx_slippage_bps,
            )

        usdc_amount = base.base_size_usdc * multiplier
        return await self._evaluate_borrow_usdc(
            usdc_amount,
            gas_price_gwei,
            eth_price_usdc,
            desired_net_profit,
            gas_units,
            okx_slippage_bps,
        )

    async def _evaluate_borrow_weth(
        self,
        weth_amount: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit_weth: float,
        gas_units: Optional[int],
        okx_slippage_bps: int,
    ) -> Optional[MorphoNativeOkxResult]:
        flash_raw = int(weth_amount * 10**WETH_DECIMALS)
        if flash_raw <= 0:
            return None
        fq = await self.native.get_firm_quote(WETH_ADDRESS, USDC_ADDRESS, flash_raw, self.taker)
        okx = await self.okx.swap_exact_in(
            USDC_ADDRESS,
            WETH_ADDRESS,
            fq.amount_out_raw,
            self.taker,
            slippage_bps=okx_slippage_bps,
        )
        gross_raw = int(okx.dst_amount_raw) - flash_raw
        gross = gross_raw / 10**WETH_DECIMALS
        gas_cost = self.estimate_gas_cost_token(gas_price_gwei, gas_units, "WETH", eth_price_usdc)
        post_gas = gross - gas_cost
        bribe_profit, bribe_wei = self._bribe(post_gas, "WETH", eth_price_usdc)
        net = post_gas - bribe_profit
        required = gas_cost + bribe_profit + max(0.0, desired_net_profit_weth)

        return MorphoNativeOkxResult(
            direction=DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX,
            flash_token=WETH_ADDRESS,
            flash_amount_raw=flash_raw,
            flash_amount_human=weth_amount,
            profit_token=WETH_ADDRESS,
            profit_symbol="WETH",
            profit_decimals=WETH_DECIMALS,
            gross_profit_raw=gross_raw,
            gross_profit=gross,
            gas_cost_profit=gas_cost,
            coinbase_bribe_profit=bribe_profit,
            coinbase_bribe_wei=bribe_wei,
            net_profit=net,
            min_profit_raw=max(0, int(required * 10**WETH_DECIMALS)),
            min_okx_amount_out_raw=int(okx.dst_amount_raw),
            desired_net_profit=desired_net_profit_weth,
            native_firm_quote=fq,
            okx_swap=okx,
            metadata={"multiplier_input": weth_amount},
        )

    async def _evaluate_borrow_usdc(
        self,
        usdc_amount: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit_usdc: float,
        gas_units: Optional[int],
        okx_slippage_bps: int,
    ) -> Optional[MorphoNativeOkxResult]:
        flash_raw = int(usdc_amount * 10**USDC_DECIMALS)
        if flash_raw <= 0:
            return None
        fq = await self.native.get_firm_quote(USDC_ADDRESS, WETH_ADDRESS, flash_raw, self.taker)
        okx = await self.okx.swap_exact_in(
            WETH_ADDRESS,
            USDC_ADDRESS,
            fq.amount_out_raw,
            self.taker,
            slippage_bps=okx_slippage_bps,
        )
        gross_raw = int(okx.dst_amount_raw) - flash_raw
        gross = gross_raw / 10**USDC_DECIMALS
        gas_cost = self.estimate_gas_cost_token(gas_price_gwei, gas_units, "USDC", eth_price_usdc)
        post_gas = gross - gas_cost
        bribe_profit, bribe_wei = self._bribe(post_gas, "USDC", eth_price_usdc)
        net = post_gas - bribe_profit
        required = gas_cost + bribe_profit + max(0.0, desired_net_profit_usdc)

        return MorphoNativeOkxResult(
            direction=DIR_BORROW_USDC_BUY_NATIVE_SELL_OKX,
            flash_token=USDC_ADDRESS,
            flash_amount_raw=flash_raw,
            flash_amount_human=usdc_amount,
            profit_token=USDC_ADDRESS,
            profit_symbol="USDC",
            profit_decimals=USDC_DECIMALS,
            gross_profit_raw=gross_raw,
            gross_profit=gross,
            gas_cost_profit=gas_cost,
            coinbase_bribe_profit=bribe_profit,
            coinbase_bribe_wei=bribe_wei,
            net_profit=net,
            min_profit_raw=max(0, int(required * 10**USDC_DECIMALS)),
            min_okx_amount_out_raw=int(okx.dst_amount_raw),
            desired_net_profit=desired_net_profit_usdc,
            native_firm_quote=fq,
            okx_swap=okx,
            metadata={"multiplier_input": usdc_amount},
        )

    def _best_borrow_weth_base(
        self,
        gas_price_gwei: float,
        eth_price_usdc: float,
        max_weth: float,
        step_weth: float,
    ) -> Optional[MorphoNativeOkxBase]:
        best: Optional[MorphoNativeOkxBase] = None
        gas_weth = self.estimate_gas_cost_token(gas_price_gwei, None, "WETH", eth_price_usdc)
        for i in range(1, int(max_weth / step_weth) + 1):
            weth_in = i * step_weth
            native = self.native.compute_sell_weth_vwap(weth_in)
            if native is None:
                continue
            usdc_out, native_vwap = native
            weth_back = self._weth_buyable_on_uni(usdc_out, max_weth * 3)
            if weth_back <= 0:
                continue
            gross = weth_back - weth_in
            est = gross - gas_weth
            uni_vwap = usdc_out / weth_back if weth_back > 0 else 0
            if best is None or est > best.estimated_profit:
                best = MorphoNativeOkxBase(
                    direction=DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX,
                    base_size_weth=weth_in,
                    base_size_usdc=usdc_out,
                    estimated_profit=est,
                    profit_symbol="WETH",
                    native_vwap=native_vwap,
                    uni_vwap=uni_vwap,
                )
        return best

    def _best_borrow_usdc_base(
        self,
        gas_price_gwei: float,
        eth_price_usdc: float,
        max_weth: float,
        step_weth: float,
    ) -> Optional[MorphoNativeOkxBase]:
        best: Optional[MorphoNativeOkxBase] = None
        gas_usdc = self.estimate_gas_cost_token(gas_price_gwei, None, "USDC", eth_price_usdc)
        for i in range(1, int(max_weth / step_weth) + 1):
            weth_bought = i * step_weth
            native = self.native.compute_buy_weth_vwap(weth_bought)
            if native is None:
                continue
            usdc_spent, native_vwap = native
            uni = self.uni.get_vwap(weth_bought, "bid")
            if uni is None:
                continue
            usdc_back = float(uni["total_usdt"])
            gross = usdc_back - usdc_spent
            est = gross - gas_usdc
            if best is None or est > best.estimated_profit:
                best = MorphoNativeOkxBase(
                    direction=DIR_BORROW_USDC_BUY_NATIVE_SELL_OKX,
                    base_size_weth=weth_bought,
                    base_size_usdc=usdc_spent,
                    estimated_profit=est,
                    profit_symbol="USDC",
                    native_vwap=native_vwap,
                    uni_vwap=usdc_back / weth_bought if weth_bought > 0 else 0,
                )
        return best

    def _weth_buyable_on_uni(self, usdc_budget: float, max_weth: float) -> float:
        lo, hi = 0.0, max_weth
        for _ in range(32):
            mid = (lo + hi) / 2
            quote = self.uni.get_vwap(mid, "ask") if mid > 0 else None
            if quote is not None and float(quote["total_usdt"]) <= usdc_budget:
                lo = mid
            else:
                hi = mid
        return lo if math.isfinite(lo) else 0.0

    @staticmethod
    def _bribe(post_gas_profit: float, profit_symbol: str, eth_price_usdc: float) -> tuple[float, int]:
        if post_gas_profit <= 0:
            return 0.0, 0
        bribe_profit = post_gas_profit * float(MORPHO_NATIVE_OKX_BRIBE_SHARE)
        if profit_symbol.upper() == "WETH":
            return bribe_profit, int(bribe_profit * 10**WETH_DECIMALS)
        if eth_price_usdc <= 0:
            return 0.0, 0
        return bribe_profit, int((bribe_profit / eth_price_usdc) * 10**WETH_DECIMALS)
