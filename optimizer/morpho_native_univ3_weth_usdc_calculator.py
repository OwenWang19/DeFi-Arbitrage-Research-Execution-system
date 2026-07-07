"""
morpho_native_univ3_weth_usdc_calculator.py

Dedicated Morpho Blue + Native + direct Uniswap V3 WETH/USDC split routing.

Path A:
  borrow WETH -> Native WETH to USDC -> Uni V3 USDC to WETH -> repay WETH.

Path B:
  borrow USDC -> Native USDC to WETH -> Uni V3 WETH to USDC -> repay USDC.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Optional

from config.settings import (
    MORPHO_NATIVE_UNIV3_BRIBE_SHARE,
    MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS,
    USDC_ADDRESS,
    USDC_DECIMALS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)

DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI = "borrow_weth_sell_native_buy_uni"
DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI = "borrow_usdc_buy_native_sell_uni"
MULTIPLIERS = [1, 0.9, 0.8, 0.6]


@dataclass
class MorphoNativeUniV3Base:
    direction: str
    base_size_weth: float
    base_size_usdc: float
    estimated_profit: float
    profit_symbol: str
    native_vwap: float
    uni_vwap: float


@dataclass
class UniV3LegQuote:
    pool_name: str
    pool_address: str
    fee: int
    zero_for_one: bool
    amount_in_raw: int
    expected_out_raw: int
    amount_in_human: float
    expected_out_human: float


@dataclass
class MorphoNativeUniV3Result:
    direction: str
    flash_token: str
    flash_amount_raw: int
    flash_amount_human: float
    profit_token: str
    profit_symbol: str
    profit_decimals: int
    native_firm_quote: FirmQuote
    uni_legs: list[UniV3LegQuote]
    min_native_amount_out_raw: int
    min_uni_amount_out_raw: int
    gross_profit_raw: int
    gross_profit: float
    gas_cost_profit: float
    coinbase_bribe_profit: float
    coinbase_bribe_wei: int
    net_profit: float
    min_profit_raw: int
    desired_net_profit: float
    metadata: dict = field(default_factory=dict)

    @property
    def is_profitable(self) -> bool:
        return self.net_profit >= self.desired_net_profit


class MorphoNativeUniV3WethUsdcCalculator:
    def __init__(
        self,
        native: NativeRFQClient,
        uni: UniswapV3Monitor,
        taker: str,
    ):
        self.native = native
        self.uni = uni
        self.taker = taker

    @staticmethod
    def estimate_gas_cost_token(
        gas_price_gwei: float,
        gas_units: Optional[int],
        profit_symbol: str,
        eth_price_usdc: float,
    ) -> float:
        gas = MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS if gas_units is None else max(0, int(gas_units))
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
    ) -> list[MorphoNativeUniV3Base]:
        candidates: list[MorphoNativeUniV3Base] = []
        borrow_weth = self._best_borrow_weth_base(gas_price_gwei, eth_price_usdc, max_weth, step_weth)
        if borrow_weth is not None:
            candidates.append(borrow_weth)
        borrow_usdc = self._best_borrow_usdc_base(gas_price_gwei, eth_price_usdc, max_weth, step_weth)
        if borrow_usdc is not None:
            candidates.append(borrow_usdc)
        return candidates

    async def evaluate_multiplier(
        self,
        base: MorphoNativeUniV3Base,
        multiplier: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit: float,
        screen_gas_units: Optional[int] = None,
        uni_slippage_bps: int = 0,
    ) -> Optional[MorphoNativeUniV3Result]:
        if base.direction == DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI:
            weth_amount = base.base_size_weth * multiplier
            return await self._evaluate_borrow_weth(
                weth_amount,
                gas_price_gwei,
                eth_price_usdc,
                desired_net_profit,
                screen_gas_units,
                uni_slippage_bps,
            )

        usdc_amount = base.base_size_usdc * multiplier
        return await self._evaluate_borrow_usdc(
            usdc_amount,
            gas_price_gwei,
            eth_price_usdc,
            desired_net_profit,
            screen_gas_units,
            uni_slippage_bps,
        )

    async def _evaluate_borrow_weth(
        self,
        weth_amount: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit_weth: float,
        screen_gas_units: Optional[int],
        uni_slippage_bps: int,
    ) -> Optional[MorphoNativeUniV3Result]:
        flash_raw = int(weth_amount * 10**WETH_DECIMALS)
        if flash_raw <= 0:
            return None

        fq = await self.native.get_firm_quote(WETH_ADDRESS, USDC_ADDRESS, flash_raw, self.taker)
        max_weth = max(weth_amount * 3.0, weth_amount + 1.0)
        buyable_weth = self._weth_buyable_on_uni_budget_raw(fq.amount_out_raw, max_weth)
        if buyable_weth <= 0:
            return None
        uni_quote = self.uni.get_vwap(buyable_weth, "ask")
        if uni_quote is None:
            return None

        legs = self._legs_from_alloc(uni_quote.get("alloc_detail", {}), "usdc_to_weth")
        legs = self._cap_leg_inputs(legs, fq.amount_out_raw, USDC_DECIMALS, WETH_DECIMALS)
        if not legs:
            return None
        uni_in_raw = sum(leg.amount_in_raw for leg in legs)
        uni_out_raw = sum(leg.expected_out_raw for leg in legs)
        if uni_in_raw > fq.amount_out_raw:
            return None

        gross_raw = uni_out_raw - flash_raw
        gross = gross_raw / 10**WETH_DECIMALS
        gas_cost = self.estimate_gas_cost_token(gas_price_gwei, screen_gas_units, "WETH", eth_price_usdc)
        post_gas = gross - gas_cost
        bribe_profit, bribe_wei = self._bribe(post_gas, "WETH", eth_price_usdc)
        net = post_gas - bribe_profit
        required = gas_cost + bribe_profit + max(0.0, desired_net_profit_weth)

        return MorphoNativeUniV3Result(
            direction=DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI,
            flash_token=WETH_ADDRESS,
            flash_amount_raw=flash_raw,
            flash_amount_human=weth_amount,
            profit_token=WETH_ADDRESS,
            profit_symbol="WETH",
            profit_decimals=WETH_DECIMALS,
            native_firm_quote=fq,
            uni_legs=legs,
            min_native_amount_out_raw=fq.amount_out_raw,
            min_uni_amount_out_raw=self._apply_slippage(uni_out_raw, uni_slippage_bps),
            gross_profit_raw=gross_raw,
            gross_profit=gross,
            gas_cost_profit=gas_cost,
            coinbase_bribe_profit=bribe_profit,
            coinbase_bribe_wei=bribe_wei,
            net_profit=net,
            min_profit_raw=max(0, int(required * 10**WETH_DECIMALS)),
            desired_net_profit=desired_net_profit_weth,
            metadata={
                "uni_input_raw": uni_in_raw,
                "uni_expected_out_raw": uni_out_raw,
                "uni_vwap": uni_quote.get("vwap", 0),
            },
        )

    async def _evaluate_borrow_usdc(
        self,
        usdc_amount: float,
        gas_price_gwei: float,
        eth_price_usdc: float,
        desired_net_profit_usdc: float,
        screen_gas_units: Optional[int],
        uni_slippage_bps: int,
    ) -> Optional[MorphoNativeUniV3Result]:
        flash_raw = int(usdc_amount * 10**USDC_DECIMALS)
        if flash_raw <= 0:
            return None

        fq = await self.native.get_firm_quote(USDC_ADDRESS, WETH_ADDRESS, flash_raw, self.taker)
        weth_out = fq.amount_out_raw / 10**WETH_DECIMALS
        uni_quote = self.uni.get_vwap(weth_out, "bid")
        if uni_quote is None:
            return None
        legs = self._legs_from_alloc(uni_quote.get("alloc_detail", {}), "weth_to_usdc")
        legs = self._cap_leg_inputs(legs, fq.amount_out_raw, WETH_DECIMALS, USDC_DECIMALS)
        if not legs:
            return None

        uni_in_raw = sum(leg.amount_in_raw for leg in legs)
        uni_out_raw = sum(leg.expected_out_raw for leg in legs)
        if uni_in_raw > fq.amount_out_raw:
            return None

        gross_raw = uni_out_raw - flash_raw
        gross = gross_raw / 10**USDC_DECIMALS
        gas_cost = self.estimate_gas_cost_token(gas_price_gwei, screen_gas_units, "USDC", eth_price_usdc)
        post_gas = gross - gas_cost
        bribe_profit, bribe_wei = self._bribe(post_gas, "USDC", eth_price_usdc)
        net = post_gas - bribe_profit
        required = gas_cost + bribe_profit + max(0.0, desired_net_profit_usdc)

        return MorphoNativeUniV3Result(
            direction=DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI,
            flash_token=USDC_ADDRESS,
            flash_amount_raw=flash_raw,
            flash_amount_human=usdc_amount,
            profit_token=USDC_ADDRESS,
            profit_symbol="USDC",
            profit_decimals=USDC_DECIMALS,
            native_firm_quote=fq,
            uni_legs=legs,
            min_native_amount_out_raw=fq.amount_out_raw,
            min_uni_amount_out_raw=self._apply_slippage(uni_out_raw, uni_slippage_bps),
            gross_profit_raw=gross_raw,
            gross_profit=gross,
            gas_cost_profit=gas_cost,
            coinbase_bribe_profit=bribe_profit,
            coinbase_bribe_wei=bribe_wei,
            net_profit=net,
            min_profit_raw=max(0, int(required * 10**USDC_DECIMALS)),
            desired_net_profit=desired_net_profit_usdc,
            metadata={
                "uni_input_raw": uni_in_raw,
                "uni_expected_out_raw": uni_out_raw,
                "uni_vwap": uni_quote.get("vwap", 0),
            },
        )

    def _best_borrow_weth_base(
        self,
        gas_price_gwei: float,
        eth_price_usdc: float,
        max_weth: float,
        step_weth: float,
    ) -> Optional[MorphoNativeUniV3Base]:
        best: Optional[MorphoNativeUniV3Base] = None
        gas_weth = self.estimate_gas_cost_token(gas_price_gwei, None, "WETH", eth_price_usdc)
        for i in range(1, int(max_weth / step_weth) + 1):
            weth_in = i * step_weth
            native = self.native.compute_sell_weth_vwap(weth_in)
            if native is None:
                continue
            usdc_out, native_vwap = native
            weth_back = self._weth_buyable_on_uni_budget(usdc_out, max(weth_in * 3.0, weth_in + 1.0))
            if weth_back <= 0:
                continue
            gross = weth_back - weth_in
            est = gross - gas_weth
            uni_vwap = usdc_out / weth_back if weth_back > 0 else 0
            if best is None or est > best.estimated_profit:
                best = MorphoNativeUniV3Base(
                    direction=DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI,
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
    ) -> Optional[MorphoNativeUniV3Base]:
        best: Optional[MorphoNativeUniV3Base] = None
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
                best = MorphoNativeUniV3Base(
                    direction=DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI,
                    base_size_weth=weth_bought,
                    base_size_usdc=usdc_spent,
                    estimated_profit=est,
                    profit_symbol="USDC",
                    native_vwap=native_vwap,
                    uni_vwap=usdc_back / weth_bought if weth_bought > 0 else 0,
                )
        return best

    def _legs_from_alloc(self, alloc_detail: dict, route: str) -> list[UniV3LegQuote]:
        legs: list[UniV3LegQuote] = []
        for pool_name, detail in alloc_detail.items():
            weth_raw = int(detail.get("weth_raw", 0) or 0)
            usdc_raw = self._quote_raw(detail)
            if weth_raw <= 0 or usdc_raw <= 0:
                continue
            ps = self.uni.get_pool_state(pool_name)
            if ps is None:
                continue
            if route == "usdc_to_weth":
                amount_in_raw = usdc_raw
                expected_out_raw = weth_raw
                amount_in_human = amount_in_raw / 10**USDC_DECIMALS
                expected_out_human = expected_out_raw / 10**WETH_DECIMALS
                zero_for_one = not bool(ps.token0_is_weth)
            elif route == "weth_to_usdc":
                amount_in_raw = weth_raw
                expected_out_raw = usdc_raw
                amount_in_human = amount_in_raw / 10**WETH_DECIMALS
                expected_out_human = expected_out_raw / 10**USDC_DECIMALS
                zero_for_one = bool(ps.token0_is_weth)
            else:
                raise ValueError(f"unknown route {route!r}")

            legs.append(
                UniV3LegQuote(
                    pool_name=pool_name,
                    pool_address=ps.address,
                    fee=int(detail.get("fee", 0) or 0),
                    zero_for_one=zero_for_one,
                    amount_in_raw=amount_in_raw,
                    expected_out_raw=expected_out_raw,
                    amount_in_human=amount_in_human,
                    expected_out_human=expected_out_human,
                )
            )
        return sorted(legs, key=lambda leg: leg.amount_in_raw, reverse=True)

    @staticmethod
    def _cap_leg_inputs(
        legs: list[UniV3LegQuote],
        max_input_raw: int,
        input_decimals: int,
        output_decimals: int,
    ) -> list[UniV3LegQuote]:
        total = sum(leg.amount_in_raw for leg in legs)
        if total <= max_input_raw:
            return legs
        diff = total - max_input_raw
        capped: list[UniV3LegQuote] = []
        for leg in legs:
            if diff <= 0:
                capped.append(leg)
                continue
            reduce_by = min(diff, leg.amount_in_raw)
            new_in = leg.amount_in_raw - reduce_by
            diff -= reduce_by
            if new_in <= 0:
                continue
            new_out = leg.expected_out_raw * new_in // max(1, leg.amount_in_raw)
            capped.append(
                UniV3LegQuote(
                    pool_name=leg.pool_name,
                    pool_address=leg.pool_address,
                    fee=leg.fee,
                    zero_for_one=leg.zero_for_one,
                    amount_in_raw=new_in,
                    expected_out_raw=new_out,
                    amount_in_human=new_in / 10**input_decimals,
                    expected_out_human=new_out / 10**output_decimals,
                )
            )
        return capped if diff <= 0 else []

    def _weth_buyable_on_uni_budget(self, usdc_budget: float, max_weth: float) -> float:
        return self._weth_buyable_on_uni_budget_raw(int(usdc_budget * 10**USDC_DECIMALS), max_weth)

    def _weth_buyable_on_uni_budget_raw(self, usdc_budget_raw: int, max_weth: float) -> float:
        lo, hi = 0.0, max_weth
        for _ in range(36):
            mid = (lo + hi) / 2
            quote = self.uni.get_vwap(mid, "ask") if mid > 0 else None
            if quote is None:
                hi = mid
                continue
            cost_raw = sum(
                self._quote_raw(detail)
                for detail in quote.get("alloc_detail", {}).values()
            )
            if cost_raw <= usdc_budget_raw:
                lo = mid
            else:
                hi = mid
        return lo if math.isfinite(lo) else 0.0

    @staticmethod
    def _quote_raw(detail: dict) -> int:
        raw = detail.get("usdt_raw")
        if raw is not None:
            return int(raw or 0)
        return int(round(float(detail.get("usdt", 0.0) or 0.0) * 10**USDC_DECIMALS))

    @staticmethod
    def _apply_slippage(amount_raw: int, slippage_bps: int) -> int:
        bps = max(0, min(10_000, int(slippage_bps)))
        return int(amount_raw * (10_000 - bps) // 10_000)

    @staticmethod
    def _bribe(post_gas_profit: float, profit_symbol: str, eth_price_usdc: float) -> tuple[float, int]:
        if post_gas_profit <= 0:
            return 0.0, 0
        bribe_profit = post_gas_profit * float(MORPHO_NATIVE_UNIV3_BRIBE_SHARE)
        if profit_symbol.upper() == "WETH":
            return bribe_profit, int(bribe_profit * 10**WETH_DECIMALS)
        if eth_price_usdc <= 0:
            return 0.0, 0
        return bribe_profit, int((bribe_profit / eth_price_usdc) * 10**WETH_DECIMALS)
