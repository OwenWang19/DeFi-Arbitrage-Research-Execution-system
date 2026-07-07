"""
aggregator_opportunity_detector.py - USDC-only Native vs aggregator screening.

First aggregator strategy direction:
  borrow USDC -> buy WETH on 1inch -> sell WETH to Native for USDC.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Optional

from config.settings import USDC_DECIMALS, WETH_DECIMALS
from feeds.native_rfq import NativeRFQClient
from feeds.oneinch_client import OneInchClient, route_contains_native
from optimizer.callback_profit_calculator import CallbackProfitCalculator

logger = logging.getLogger(__name__)

DEFAULT_AGG_FLASH_USDC_GRID = [
    100.0,
    250.0,
    500.0,
    1_000.0,
    2_000.0,
    5_000.0,
    10_000.0,
    15_000.0,
    20_000.0,
    30_000.0,
    50_000.0,
    75_000.0,
    100_000.0,
]

DEFAULT_AGG_WETH_NOTIONAL_GRID = [
    10.0,
    20.0,
    30.0,
    40.0,
    50.0,
    100.0,
    150.0,
    200.0,
    250.0,
    300.0,
]


@dataclass
class AggregatorOpportunity:
    provider: str
    flash_amount_usdc: float
    size_weth: float
    aggregator_cost_usdc: float
    native_out_usdc: float
    native_vwap: float
    aggregator_vwap: float
    spread_bps: float
    estimated_profit_quote: float
    protocols: object
    provider_gas_units: int | None = None
    gas_cost_quote: float = 0.0
    route_summary: str = ""


class AggregatorOpportunityDetector:
    def __init__(
        self,
        native_client: NativeRFQClient,
        oneinch_client: OneInchClient | None = None,
        providers: Optional[list[object]] = None,
        taker: str | None = None,
        size_grid: Optional[list[float]] = None,
    ):
        self.native = native_client
        if providers is None:
            providers = [oneinch_client] if oneinch_client is not None else []
        self.providers = [p for p in providers if p is not None]
        self.taker = taker
        weth_grid_env = os.environ.get("AGG_WETH_NOTIONAL_GRID", "")
        grid_env = os.environ.get("AGG_FLASH_USDC_GRID", "")
        self.refine_steps = int(os.environ.get("AGG_REFINE_STEPS", "50"))
        self.screen_refine_steps = int(os.environ.get("AGG_SCREEN_REFINE_STEPS", "0"))
        self.quote_concurrency = int(os.environ.get("AGG_QUOTE_CONCURRENCY", "6"))
        if size_grid is not None:
            self.size_grid = size_grid
            self.grid_is_weth_notional = False
        elif weth_grid_env:
            self.size_grid = [float(x.strip()) for x in weth_grid_env.split(",") if x.strip()]
            self.grid_is_weth_notional = True
        elif grid_env:
            self.size_grid = [float(x.strip()) for x in grid_env.split(",") if x.strip()]
            self.grid_is_weth_notional = False
        else:
            self.size_grid = DEFAULT_AGG_WETH_NOTIONAL_GRID
            self.grid_is_weth_notional = True

    async def find_best_candidate(
        self,
        gas_cost_quote: float,
        min_profit_quote: float = 0.0,
    ) -> Optional[AggregatorOpportunity]:
        candidates = await self.find_top_candidates(
            gas_cost_quote,
            min_profit_quote=min_profit_quote,
            limit=1,
        )
        return candidates[0] if candidates else None

    async def find_top_candidates(
        self,
        gas_cost_quote: float,
        min_profit_quote: float = 0.0,
        limit: int = 2,
        gas_price_gwei: float | None = None,
        eth_price_quote: float | None = None,
    ) -> list[AggregatorOpportunity]:
        best: Optional[AggregatorOpportunity] = None
        best_coarse_index: Optional[int] = None
        all_candidates: list[AggregatorOpportunity] = []
        flash_grid = self._flash_grid()
        stats: dict[str, int] = {
            "quoted": 0,
            "native_no_liquidity": 0,
            "provider_error": 0,
            "native_route_blocked": 0,
            "unsupported_provider_route": 0,
        }
        samples: list[str] = []
        coarse_results = await self._quote_many(
            flash_grid,
            gas_cost_quote,
            gas_price_gwei=gas_price_gwei,
            eth_price_quote=eth_price_quote,
        )
        for i, (flash_usdc, point, reason) in enumerate(coarse_results):
            if point is None:
                stats[reason] = stats.get(reason, 0) + 1
                if len(samples) < 4:
                    samples.append(f"{flash_usdc:g}USDC:{reason}")
                continue
            stats["quoted"] += 1
            all_candidates.append(point)
            if best is None or point.estimated_profit_quote > best.estimated_profit_quote:
                best = point
                best_coarse_index = i

        refined_count = 0
        if best is not None and best_coarse_index is not None and self.screen_refine_steps > 0 and len(flash_grid) > 1:
            low, high = self._refine_bounds(flash_grid, best_coarse_index)
            seen = {round(x, 6) for x in flash_grid}
            logger.info(
                "Aggregator refining around coarseBest=%.2fUSDC bounds=[%.2f, %.2f] steps=%d",
                best.flash_amount_usdc,
                low,
                high,
                self.screen_refine_steps,
            )
            refine_grid = []
            for step in range(1, self.screen_refine_steps):
                flash_usdc = low + (high - low) * step / self.screen_refine_steps
                key = round(flash_usdc, 6)
                if key in seen:
                    continue
                refine_grid.append(flash_usdc)
            refine_results = await self._quote_many(
                refine_grid,
                gas_cost_quote,
                gas_price_gwei=gas_price_gwei,
                eth_price_quote=eth_price_quote,
            )
            for flash_usdc, point, reason in refine_results:
                if point is None:
                    stats[reason] = stats.get(reason, 0) + 1
                    if len(samples) < 4:
                        samples.append(f"{flash_usdc:g}USDC:{reason}")
                    continue
                refined_count += 1
                stats["quoted"] += 1
                all_candidates.append(point)
                if point.estimated_profit_quote > best.estimated_profit_quote:
                    best = point

        logger.info(
            "Aggregator screen stats quoted=%d nativeNoLiq=%d providerErr=%d "
            "nativeRouteBlocked=%d unsupported=%d refined=%d samples=%s",
            stats["quoted"],
            stats["native_no_liquidity"],
            stats["provider_error"],
            stats["native_route_blocked"],
            stats["unsupported_provider_route"],
            refined_count,
            ", ".join(samples) if samples else "-",
        )
        selected = [
            candidate
            for candidate in sorted(
                all_candidates,
                key=lambda c: c.estimated_profit_quote,
                reverse=True,
            )
            if candidate.estimated_profit_quote > min_profit_quote
        ][: max(1, limit)]
        if best:
            logger.info(
                "Aggregator best screen provider=%s flash=%.2fUSDC size=%.4fW estNet=%.4f USDC "
                "native=%.2f aggCost=%.2f selectedExact=%d",
                best.provider,
                best.flash_amount_usdc,
                best.size_weth,
                best.estimated_profit_quote,
                best.native_vwap,
                best.aggregator_vwap,
                len(selected),
            )
        return selected

    def _flash_grid(self) -> list[float]:
        if not self.grid_is_weth_notional:
            return sorted(self.size_grid)
        price = self._eth_price_quote()
        return sorted(weth * price for weth in self.size_grid)

    def _eth_price_quote(self) -> float:
        book = self.native.orderbook
        if not book:
            return 0.0
        candidates = [book.best_sell_price(), book.best_buy_price()]
        candidates = [x for x in candidates if x > 0]
        return max(candidates) if candidates else 0.0

    @staticmethod
    def _refine_bounds(grid: list[float], index: int) -> tuple[float, float]:
        if index <= 0:
            return grid[0], grid[1]
        if index >= len(grid) - 1:
            return grid[-2], grid[-1]
        return grid[index - 1], grid[index + 1]

    async def _quote_many(
        self,
        flash_grid: list[float],
        gas_cost_quote: float,
        gas_price_gwei: float | None = None,
        eth_price_quote: float | None = None,
    ) -> list[tuple[float, Optional[AggregatorOpportunity], str]]:
        sem = asyncio.Semaphore(max(1, self.quote_concurrency))
        work = [
            (provider, flash_usdc)
            for provider in self.providers
            for flash_usdc in flash_grid
        ]

        async def worker(provider: object, flash_usdc: float) -> tuple[float, Optional[AggregatorOpportunity], str]:
            async with sem:
                point, reason = await self._quote_size(
                    provider,
                    flash_usdc,
                    gas_cost_quote,
                    gas_price_gwei=gas_price_gwei,
                    eth_price_quote=eth_price_quote,
                )
                return flash_usdc, point, reason

        return await asyncio.gather(*(worker(provider, x) for provider, x in work))

    async def _quote_size(
        self,
        provider: object,
        flash_amount_usdc: float,
        gas_cost_quote: float,
        gas_price_gwei: float | None = None,
        eth_price_quote: float | None = None,
    ) -> tuple[Optional[AggregatorOpportunity], str]:
        usdc_raw = int(flash_amount_usdc * 10 ** USDC_DECIMALS)
        provider_name = getattr(provider, "name", provider.__class__.__name__)
        try:
            try:
                quote = await provider.quote_usdc_to_weth(usdc_raw, taker=self.taker)
            except TypeError:
                quote = await provider.quote_usdc_to_weth(usdc_raw)
        except Exception as exc:
            logger.warning("%s quote failed flash=%.4fUSDC: %s", provider_name, flash_amount_usdc, exc)
            return None, "provider_error"

        unsupported = getattr(quote, "unsupported_reason", "") or ""
        if unsupported:
            logger.info(
                "%s quote skipped flash=%.4fUSDC unsupported=%s",
                provider_name,
                flash_amount_usdc,
                unsupported,
            )
            return None, "unsupported_provider_route"

        contains_native, hits = route_contains_native(quote.protocols)
        if contains_native:
            logger.info(
                "%s quote route skipped flash=%.4fUSDC Native hits=%s",
                provider_name,
                flash_amount_usdc,
                "; ".join(hits),
            )
            return None, "native_route_blocked"

        size_weth = quote.dst_amount_raw / 10 ** WETH_DECIMALS
        native_result = self.native.get_vwap(size_weth, "bid")
        if native_result is None:
            return None, "native_no_liquidity"

        native_out = native_result["total_usdt"]
        native_vwap = native_out / size_weth if size_weth > 0 else 0
        aggregator_vwap = flash_amount_usdc / size_weth if size_weth > 0 else 0
        gross = native_out - flash_amount_usdc
        provider_gas = getattr(quote, "gas", None)
        candidate_gas_cost = gas_cost_quote
        if provider_gas and gas_price_gwei is not None and eth_price_quote is not None:
            candidate_gas_cost = CallbackProfitCalculator.estimate_gas_cost_quote(
                gas_price_gwei,
                eth_price_quote,
                provider_gas,
            )
        est_profit = gross - candidate_gas_cost
        mid = (native_vwap + aggregator_vwap) / 2 if native_vwap + aggregator_vwap > 0 else 1
        spread = abs(aggregator_vwap - native_vwap) / mid * 10_000
        return AggregatorOpportunity(
            provider=quote.provider,
            flash_amount_usdc=flash_amount_usdc,
            size_weth=size_weth,
            aggregator_cost_usdc=flash_amount_usdc,
            native_out_usdc=native_out,
            native_vwap=native_vwap,
            aggregator_vwap=aggregator_vwap,
            spread_bps=spread,
            estimated_profit_quote=est_profit,
            protocols=quote.protocols,
            provider_gas_units=provider_gas,
            gas_cost_quote=candidate_gas_cost,
            route_summary=_route_summary(quote.protocols),
        ), "quoted"


def _route_summary(protocols: object) -> str:
    hits: list[str] = []

    def walk(obj: object) -> None:
        if isinstance(obj, dict):
            source = obj.get("source") or obj.get("name") or obj.get("protocol")
            if isinstance(source, str):
                hits.append(source)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(protocols)
    seen: list[str] = []
    for hit in hits:
        if hit not in seen:
            seen.append(hit)
    return " > ".join(seen[:8])
