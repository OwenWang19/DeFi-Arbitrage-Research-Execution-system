"""
aggregator_profit_calculator.py - Exact USDC-only Native/Morpho/aggregator profit.

Execution direction:
  borrow USDC -> 1inch USDC/WETH -> Native WETH/USDC -> repay USDC.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from typing import Optional, Tuple

from config.settings import USDC_ADDRESS, USDC_DECIMALS, WETH_ADDRESS, WETH_DECIMALS
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.oneinch_client import OneInchClient, OneInchSwap, route_contains_native
from optimizer.callback_profit_calculator import CallbackProfitCalculator

logger = logging.getLogger(__name__)

AGG_BRIBE_SHARE = float(os.environ.get("AGG_BRIBE_SHARE", "0.80"))
AGG_MIN_LIVE_PROFIT_QUOTE = float(os.environ.get("AGG_MIN_LIVE_PROFIT_QUOTE", "0.5"))
AGG_SUPPORTS_SEPARATE_SPENDER = os.environ.get("AGG_SUPPORTS_SEPARATE_SPENDER", "0").lower() in ("1", "true", "yes")


@dataclass
class AggregatorProfitResult:
    provider: str
    size_weth: float
    flash_amount_raw: int
    aggregator_amount_in_usdc: float
    aggregator_amount_out_weth: float
    native_amount_out_usdc: float
    gross_profit_quote: float
    gas_cost_quote: float
    coinbase_bribe_quote: float
    coinbase_bribe_wei: int
    min_profit_quote: float
    min_profit_raw: int
    min_aggregator_weth_out_raw: int
    net_profit_quote: float
    is_profitable: bool
    route_hits: list[str]
    native_firm_quote: FirmQuote
    aggregator_swap: OneInchSwap


class AggregatorProfitCalculator:
    def __init__(
        self,
        native_client: NativeRFQClient,
        oneinch_client: OneInchClient | None = None,
        providers: list[object] | None = None,
    ):
        self.native = native_client
        if providers is None:
            providers = [oneinch_client] if oneinch_client is not None else []
        self.providers = {getattr(p, "name", p.__class__.__name__): p for p in providers if p is not None}

    async def evaluate(
        self,
        flash_amount_usdc: float,
        contract_address: str,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: float = AGG_MIN_LIVE_PROFIT_QUOTE,
        slippage_bps: int = 50,
        provider_name: str = "1inch",
    ) -> Optional[AggregatorProfitResult]:
        flash_raw = int(flash_amount_usdc * 10 ** USDC_DECIMALS)
        provider = self.providers.get(provider_name)
        if provider is None:
            logger.warning("No aggregator provider named %s", provider_name)
            return None
        try:
            swap = await provider.swap_usdc_to_weth(
                flash_raw,
                contract_address,
                slippage_bps=slippage_bps,
                disable_estimate=True,
            )
        except Exception as exc:
            logger.warning("%s exact swap failed flash=%.6fUSDC: %s", provider_name, flash_amount_usdc, exc)
            return None

        unsupported = getattr(swap, "unsupported_reason", "") or ""
        if AGG_SUPPORTS_SEPARATE_SPENDER and unsupported.startswith("spender_differs_from_call_target:"):
            unsupported = ""
        spender = getattr(swap, "approval_spender", None)
        router = getattr(swap, "router", None)
        if (
            not unsupported
            and not AGG_SUPPORTS_SEPARATE_SPENDER
            and spender
            and router
            and spender.lower() != router.lower()
        ):
            unsupported = f"spender_differs_from_call_target:{spender}"
        if unsupported:
            logger.warning("%s route rejected: unsupported by current contract: %s", provider_name, unsupported)
            return None

        contains_native, hits = route_contains_native(swap.protocols, swap.calldata)
        if contains_native:
            logger.warning("%s route rejected: contains Native-like source: %s", provider_name, "; ".join(hits))
            return None

        min_weth_out_raw = int(swap.dst_amount_raw * max(0, 10_000 - slippage_bps) / 10_000)
        try:
            fq = await self.native.get_firm_quote(
                WETH_ADDRESS,
                USDC_ADDRESS,
                min_weth_out_raw,
                contract_address,
            )
        except Exception as exc:
            logger.warning("Native exact firm quote failed flash=%.6fUSDC: %s", flash_amount_usdc, exc)
            return None

        return self.calculate_exact(
            fq,
            swap,
            gas_price_gwei,
            eth_price_quote,
            gas_units,
            min_live_profit_quote,
            hits,
            min_weth_out_raw,
        )

    def calculate_exact(
        self,
        fq: FirmQuote,
        swap: OneInchSwap,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: float,
        route_hits: Optional[list[str]] = None,
        min_aggregator_weth_out_raw: int = 0,
    ) -> AggregatorProfitResult:
        gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
            gas_price_gwei,
            eth_price_quote,
            gas_units,
        )
        aggregator_in = swap.amount_raw / 10 ** USDC_DECIMALS
        aggregator_out_weth = swap.dst_amount_raw / 10 ** WETH_DECIMALS
        native_out = fq.amount_out_raw / 10 ** USDC_DECIMALS
        gross_profit = native_out - aggregator_in
        post_gas_profit = gross_profit - gas_cost
        bribe_quote, bribe_wei = _bribe_from_post_gas_profit(post_gas_profit, eth_price_quote)
        net_profit = post_gas_profit - bribe_quote
        min_profit_quote = max(0.0, gas_cost + bribe_quote + min_live_profit_quote)
        min_profit_raw = int(min_profit_quote * 10 ** USDC_DECIMALS)
        return AggregatorProfitResult(
            provider=getattr(swap, "provider", "unknown"),
            size_weth=aggregator_out_weth,
            flash_amount_raw=swap.amount_raw,
            aggregator_amount_in_usdc=aggregator_in,
            aggregator_amount_out_weth=aggregator_out_weth,
            native_amount_out_usdc=native_out,
            gross_profit_quote=gross_profit,
            gas_cost_quote=gas_cost,
            coinbase_bribe_quote=bribe_quote,
            coinbase_bribe_wei=bribe_wei,
            min_profit_quote=min_profit_quote,
            min_profit_raw=min_profit_raw,
            min_aggregator_weth_out_raw=min_aggregator_weth_out_raw,
            net_profit_quote=net_profit,
            is_profitable=net_profit >= min_live_profit_quote,
            route_hits=route_hits or [],
            native_firm_quote=fq,
            aggregator_swap=swap,
        )

    def reprice_existing(
        self,
        result: AggregatorProfitResult,
        gas_price_gwei: float,
        eth_price_quote: float,
        gas_units: Optional[int],
        min_live_profit_quote: float,
    ) -> AggregatorProfitResult:
        recalculated = self.calculate_exact(
            result.native_firm_quote,
            result.aggregator_swap,
            gas_price_gwei,
            eth_price_quote,
            gas_units,
            min_live_profit_quote,
            result.route_hits,
            result.min_aggregator_weth_out_raw,
        )
        return replace(recalculated)


def _bribe_from_post_gas_profit(post_gas_profit_quote: float, eth_price_quote: float) -> Tuple[float, int]:
    if post_gas_profit_quote <= 0 or eth_price_quote <= 0:
        return 0.0, 0
    bribe_quote = post_gas_profit_quote * AGG_BRIBE_SHARE
    bribe_wei = int((bribe_quote / eth_price_quote) * 10 ** WETH_DECIMALS)
    return bribe_quote, bribe_wei
