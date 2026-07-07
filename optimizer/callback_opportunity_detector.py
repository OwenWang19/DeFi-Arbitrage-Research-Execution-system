"""
callback_opportunity_detector.py - Single-pool callback opportunity detection.

This keeps the market the same as the flash-loan strategy:
  Native WETH/USDT firm quotes vs Uniswap V3 WETH/USDT pools.

The execution model is different:
  one selected Uniswap V3 pool.swap triggers uniswapV3SwapCallback, and the
  callback executes the Native leg before repaying the pool.

Version 1 deliberately chooses one pool per transaction instead of splitting
across all fee tiers. The detector still evaluates all configured pools and
returns the best single-pool candidate.
"""

import logging
from dataclasses import dataclass
from typing import List, Optional, Sequence

from config.settings import MIN_PROFIT_QUOTE, MIN_TRADE_SIZE_WETH, MAX_TRADE_SIZE_QUOTE
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)

MIN_SCREEN_SPREAD_BPS: float = 5.0
DEFAULT_SIZE_GRID: List[float] = [
    0.0,
    0.001,
    0.005,
] + [
    round(i / 4, 2) for i in range(1, 21)
] + [
    float(i) for i in range(6, 31)
]
REFINE_MAX_POINTS: int = 20
REFINE_MIN_STEP_WETH: float = 0.0


@dataclass
class CallbackOpportunity:
    direction: str
    pool_name: str
    pool_address: str
    size_weth: float
    estimated_profit_quote: float
    native_vwap: float
    uni_vwap: float
    spread_bps: float


@dataclass
class _SinglePoolPoint:
    pool_name: str
    pool_address: str
    size_weth: float
    cost_usdt: float
    revenue_usdt: float
    profit_quote: float
    native_vwap: float
    uni_vwap: float


class CallbackOpportunityDetector:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor: UniswapV3Monitor,
        size_grid: Optional[List[float]] = None,
    ):
        self._native = native_client
        self._uni = uni_monitor
        self._sizes = size_grid or DEFAULT_SIZE_GRID
        self.last_best_candidate: Optional[CallbackOpportunity] = None

    def detect(
        self,
        gas_cost_quote: float,
        min_profit_quote: Optional[float] = None,
    ) -> Optional[CallbackOpportunity]:
        if self._native.orderbook is None or not self._uni.is_ready():
            self.last_best_candidate = None
            return None

        self.last_best_candidate = self.find_best_candidate(gas_cost_quote)
        if self.last_best_candidate is None:
            return None

        candidates: List[CallbackOpportunity] = []
        for direction in ("buy_native_sell_uni", "buy_uni_sell_native"):
            opp = self.find_best_opportunity(
                direction,
                gas_cost_quote,
                min_profit_quote=min_profit_quote,
            )
            if opp is not None:
                candidates.append(opp)

        if not candidates:
            return None

        best = max(candidates, key=lambda x: x.estimated_profit_quote)
        logger.info(
            f"Callback opportunity [{best.direction}] pool={best.pool_name} "
            f"size={best.size_weth:.4f}WETH est_profit=${best.estimated_profit_quote:.2f}"
        )
        return best

    def find_best_candidate(self, gas_cost_quote: float) -> Optional[CallbackOpportunity]:
        candidates: List[CallbackOpportunity] = []
        for direction in ("buy_native_sell_uni", "buy_uni_sell_native"):
            best = self._find_best_point(direction, gas_cost_quote)
            if best is not None:
                candidates.append(self._to_opportunity(direction, best))
        if not candidates:
            return None
        return max(candidates, key=lambda x: x.estimated_profit_quote)

    def find_best_opportunity(
        self,
        direction: str,
        gas_cost_quote: float,
        min_profit_quote: Optional[float] = None,
    ) -> Optional[CallbackOpportunity]:
        best = self._find_best_point(direction, gas_cost_quote)
        threshold = float(MIN_PROFIT_QUOTE) if min_profit_quote is None else min_profit_quote
        if best is None or best.profit_quote <= threshold:
            return None
        return self._to_opportunity(direction, best)

    def _find_best_point(
        self,
        direction: str,
        gas_cost_quote: float,
    ) -> Optional[_SinglePoolPoint]:
        max_size_weth = float(MAX_TRADE_SIZE_QUOTE) / max(self._uni.get_spot_price(), 1.0)
        sizes = self._candidate_sizes(max_size_weth)
        if not sizes:
            return None

        points, best = self._scan_sizes(direction, sizes, gas_cost_quote)
        if not points:
            return None

        refine_sizes = self._refine_sizes_around_best(points, best, max_size_weth)
        if refine_sizes:
            _, refined = self._scan_sizes(direction, refine_sizes, gas_cost_quote)
            if refined and (best is None or refined.profit_quote > best.profit_quote):
                best = refined

        return best

    def _candidate_sizes(self, max_size_weth: float) -> List[float]:
        min_size = float(MIN_TRADE_SIZE_WETH)
        sizes = {s for s in self._sizes if min_size <= s <= max_size_weth}
        if min_size <= max_size_weth:
            sizes.add(min_size)
        return sorted(sizes)

    def _scan_sizes(
        self,
        direction: str,
        sizes: Sequence[float],
        gas_cost_quote: float,
    ) -> tuple[List[_SinglePoolPoint], Optional[_SinglePoolPoint]]:
        points: List[_SinglePoolPoint] = []
        best: Optional[_SinglePoolPoint] = None

        for size in sizes:
            point = self._best_pool_point(direction, size, gas_cost_quote)
            if point is None:
                break

            points.append(point)
            if best is None or point.profit_quote > best.profit_quote:
                best = point

        return points, best

    def _best_pool_point(
        self,
        direction: str,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[_SinglePoolPoint]:
        best: Optional[_SinglePoolPoint] = None
        for pool in self._uni.pool_summary():
            point = self._quote_point(direction, pool["name"], size_weth, gas_cost_quote)
            if point is None:
                continue
            if best is None or point.profit_quote > best.profit_quote:
                best = point
        return best

    def _quote_point(
        self,
        direction: str,
        pool_name: str,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[_SinglePoolPoint]:
        result = self._quote_cost_revenue(direction, pool_name, size_weth)
        if result is None:
            return None
        cost_usdt, revenue_usdt, native_vwap, uni_vwap, pool_address = result
        profit = revenue_usdt - cost_usdt - gas_cost_quote
        return _SinglePoolPoint(
            pool_name=pool_name,
            pool_address=pool_address,
            size_weth=size_weth,
            cost_usdt=cost_usdt,
            revenue_usdt=revenue_usdt,
            profit_quote=profit,
            native_vwap=native_vwap,
            uni_vwap=uni_vwap,
        )

    def _quote_cost_revenue(self, direction: str, pool_name: str, size_weth: float):
        if direction == "buy_native_sell_uni":
            native_result = self._native.get_vwap(size_weth, "ask")
            uni_result = self._uni.get_vwap_for_pool(pool_name, size_weth, "bid")
            if native_result is None or uni_result is None:
                return None
            return (
                native_result["total_usdt"],
                uni_result["total_usdt"],
                native_result["vwap"],
                uni_result["vwap"],
                uni_result["pool_address"],
            )

        if direction == "buy_uni_sell_native":
            uni_result = self._uni.get_vwap_for_pool(pool_name, size_weth, "ask")
            native_result = self._native.get_vwap(size_weth, "bid")
            if native_result is None or uni_result is None:
                return None
            return (
                uni_result["total_usdt"],
                native_result["total_usdt"],
                native_result["vwap"],
                uni_result["vwap"],
                uni_result["pool_address"],
            )

        return None

    def _refine_sizes_around_best(
        self,
        coarse_points: Sequence[_SinglePoolPoint],
        best: Optional[_SinglePoolPoint],
        max_size_weth: float,
    ) -> List[float]:
        if best is None or len(coarse_points) < 2:
            return []

        best_idx = next(
            (i for i, p in enumerate(coarse_points) if p.size_weth == best.size_weth),
            None,
        )
        if best_idx is None:
            return []

        left = coarse_points[best_idx - 1] if best_idx > 0 else None
        right = (
            coarse_points[best_idx + 1]
            if best_idx < len(coarse_points) - 1
            else None
        )
        if left is None and right is None:
            return []

        if left is None:
            low = best.size_weth
            high = right.size_weth
        elif right is None:
            low = left.size_weth
            high = best.size_weth
        elif left.profit_quote >= right.profit_quote:
            low = left.size_weth
            high = best.size_weth
        else:
            low = best.size_weth
            high = right.size_weth

        low = max(float(MIN_TRADE_SIZE_WETH), low)
        high = min(max_size_weth, high)
        if high <= low:
            return []

        step = (high - low) / REFINE_MAX_POINTS
        if step <= 0:
            return []
        sizes: List[float] = []
        size = low
        while size <= high + 1e-12:
            sizes.append(round(size, 8))
            size += step
        if sizes[-1] < high:
            sizes.append(round(high, 8))
        return sizes

    @staticmethod
    def _to_opportunity(direction: str, point: _SinglePoolPoint) -> CallbackOpportunity:
        mid = (
            (point.native_vwap + point.uni_vwap) / 2
            if (point.native_vwap + point.uni_vwap) > 0
            else 1
        )
        spread_bps = abs(point.native_vwap - point.uni_vwap) / mid * 10_000
        return CallbackOpportunity(
            direction=direction,
            pool_name=point.pool_name,
            pool_address=point.pool_address,
            size_weth=point.size_weth,
            estimated_profit_quote=point.profit_quote,
            native_vwap=point.native_vwap,
            uni_vwap=point.uni_vwap,
            spread_bps=spread_bps,
        )
