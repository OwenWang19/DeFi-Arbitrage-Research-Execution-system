"""
callback_router_detector.py - Chain-off split-route callback opportunity detection.

This is the first, non-executing step toward a router-style callback strategy.
It prices Native WETH/quote orderbook against a split route across all configured
Uniswap V3 pools for the same pair. The current deployed callback contract still
executes only one pool; this module is for research and sizing before a new
router callback contract is written.
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from config.settings import MIN_PROFIT_QUOTE, MAX_TRADE_SIZE_QUOTE
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import (
    REFINE_MAX_POINTS,
)

logger = logging.getLogger(__name__)

ROUTER_SIZE_GRID: List[float] = [
    0.2,
    1.0,
    5.0,
    10.0,
    15.0,
    20.0,
    25.0,
    30.0,
    40.0,
    50.0,
    60.0,
    70.0,
    80.0,
    90.0,
    100.0,
    110.0,
    120.0,
    130.0,
    140.0,
    150.0,
    200.0,
]


@dataclass
class RouterLeg:
    pool_name: str
    pool_address: str
    fee: int
    size_weth: float
    quote_amount: float
    pct: float


@dataclass
class RouterOpportunity:
    direction: str
    size_weth: float
    estimated_profit_quote: float
    native_vwap: float
    amm_vwap: float
    spread_bps: float
    native_quote_amount: float
    amm_quote_amount: float
    legs: List[RouterLeg] = field(default_factory=list)

    @property
    def route_summary(self) -> str:
        active = [leg for leg in self.legs if leg.size_weth > 0]
        if not active:
            return "<empty>"
        return " + ".join(
            f"{leg.pool_name}:{leg.size_weth:.4f}W({leg.pct:.1f}%)"
            for leg in active
        )


@dataclass
class _RouterPoint:
    direction: str
    size_weth: float
    cost_quote: float
    revenue_quote: float
    profit_quote: float
    native_vwap: float
    amm_vwap: float
    legs: List[RouterLeg]


class CallbackRouterDetector:
    """Find best Native vs multi-Uniswap-pool split-route opportunities."""

    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor: UniswapV3Monitor,
        size_grid: Optional[List[float]] = None,
    ):
        self._native = native_client
        self._uni = uni_monitor
        self._sizes = size_grid or ROUTER_SIZE_GRID
        self.last_best_candidate: Optional[RouterOpportunity] = None

    def detect(
        self,
        gas_cost_quote: float,
        min_profit_quote: Optional[float] = None,
        directions: Sequence[str] = ("buy_native_sell_uni_split",),
    ) -> Optional[RouterOpportunity]:
        """Return the best executable-threshold split candidate.

        Default direction follows the traced large Native arbs: buy WETH from
        Native, then sell WETH into one or more Uniswap V3 pools.
        """
        if self._native.orderbook is None or not self._uni.is_ready():
            self.last_best_candidate = None
            return None

        self.last_best_candidate = self.find_best_candidate(gas_cost_quote, directions)
        threshold = float(MIN_PROFIT_QUOTE) if min_profit_quote is None else min_profit_quote
        candidates = [
            opp
            for direction in directions
            if (opp := self.find_best_opportunity(direction, gas_cost_quote, threshold)) is not None
        ]
        if not candidates:
            return None

        best = max(candidates, key=lambda x: x.estimated_profit_quote)
        logger.info(
            "Router opportunity [%s] size=%.4fW est_profit=%.4f route=%s",
            best.direction,
            best.size_weth,
            best.estimated_profit_quote,
            best.route_summary,
        )
        return best

    def find_best_candidate(
        self,
        gas_cost_quote: float,
        directions: Sequence[str] = ("buy_native_sell_uni_split",),
    ) -> Optional[RouterOpportunity]:
        candidates: List[RouterOpportunity] = []
        for direction in directions:
            best = self._find_best_point(direction, gas_cost_quote)
            if best is not None:
                candidates.append(self._to_opportunity(best))
        if not candidates:
            return None
        return max(candidates, key=lambda x: x.estimated_profit_quote)

    def opportunity_for_size(
        self,
        direction: str,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[RouterOpportunity]:
        """Quote an exact WETH size with the current split router state."""
        point = self._quote_point(direction, size_weth, gas_cost_quote)
        if point is None:
            return None
        return self._to_opportunity(point)

    def find_best_opportunity(
        self,
        direction: str,
        gas_cost_quote: float,
        min_profit_quote: float,
    ) -> Optional[RouterOpportunity]:
        best = self._find_best_point(direction, gas_cost_quote)
        if best is None or best.profit_quote <= min_profit_quote:
            return None
        return self._to_opportunity(best)

    def _find_best_point(
        self,
        direction: str,
        gas_cost_quote: float,
    ) -> Optional[_RouterPoint]:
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
        return sorted({s for s in self._sizes if 0 < s <= max_size_weth})

    def _scan_sizes(
        self,
        direction: str,
        sizes: Sequence[float],
        gas_cost_quote: float,
    ) -> tuple[List[_RouterPoint], Optional[_RouterPoint]]:
        points: List[_RouterPoint] = []
        best: Optional[_RouterPoint] = None

        for size in sizes:
            point = self._quote_point(direction, size, gas_cost_quote)
            if point is None:
                break

            points.append(point)
            if best is None or point.profit_quote > best.profit_quote:
                best = point

        return points, best

    def _quote_point(
        self,
        direction: str,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[_RouterPoint]:
        if direction == "buy_native_sell_uni_split":
            native_result = self._native.get_vwap(size_weth, "ask")
            amm_result = self._uni.get_vwap(size_weth, "bid")
            if native_result is None or amm_result is None:
                return None
            cost_quote = native_result["total_usdt"]
            revenue_quote = amm_result["total_usdt"]
            native_vwap = native_result["vwap"]
            amm_vwap = amm_result["vwap"]
        elif direction == "buy_uni_split_sell_native":
            amm_result = self._uni.get_vwap(size_weth, "ask")
            native_result = self._native.get_vwap(size_weth, "bid")
            if native_result is None or amm_result is None:
                return None
            cost_quote = amm_result["total_usdt"]
            revenue_quote = native_result["total_usdt"]
            native_vwap = native_result["vwap"]
            amm_vwap = amm_result["vwap"]
        else:
            return None

        profit = revenue_quote - cost_quote - gas_cost_quote
        return _RouterPoint(
            direction=direction,
            size_weth=size_weth,
            cost_quote=cost_quote,
            revenue_quote=revenue_quote,
            profit_quote=profit,
            native_vwap=native_vwap,
            amm_vwap=amm_vwap,
            legs=self._legs_from_alloc(amm_result.get("alloc_detail", {})),
        )

    def _legs_from_alloc(self, alloc_detail: Dict[str, Dict]) -> List[RouterLeg]:
        legs: List[RouterLeg] = []
        for pool_name, detail in alloc_detail.items():
            ps = self._uni.get_pool_state(pool_name)
            legs.append(
                RouterLeg(
                    pool_name=pool_name,
                    pool_address=ps.address if ps else "",
                    fee=int(detail.get("fee", 0)),
                    size_weth=float(detail.get("weth", 0.0)),
                    quote_amount=float(detail.get("usdt", 0.0)),
                    pct=float(detail.get("pct", 0.0)),
                )
            )
        return sorted(legs, key=lambda leg: leg.size_weth, reverse=True)

    def _refine_sizes_around_best(
        self,
        coarse_points: Sequence[_RouterPoint],
        best: Optional[_RouterPoint],
        max_size_weth: float,
    ) -> List[float]:
        if best is None or len(coarse_points) < 2:
            return []

        best_idx = next(
            (i for i, point in enumerate(coarse_points) if point.size_weth == best.size_weth),
            None,
        )
        if best_idx is None:
            return []

        left = coarse_points[best_idx - 1] if best_idx > 0 else None
        right = coarse_points[best_idx + 1] if best_idx < len(coarse_points) - 1 else None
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

        low = max(0.0, low)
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
    def _to_opportunity(point: _RouterPoint) -> RouterOpportunity:
        mid = (
            (point.native_vwap + point.amm_vwap) / 2
            if (point.native_vwap + point.amm_vwap) > 0
            else 1
        )
        spread_bps = abs(point.native_vwap - point.amm_vwap) / mid * 10_000
        return RouterOpportunity(
            direction=point.direction,
            size_weth=point.size_weth,
            estimated_profit_quote=point.profit_quote,
            native_vwap=point.native_vwap,
            amm_vwap=point.amm_vwap,
            spread_bps=spread_bps,
            native_quote_amount=point.cost_quote
            if point.direction == "buy_native_sell_uni_split"
            else point.revenue_quote,
            amm_quote_amount=point.revenue_quote
            if point.direction == "buy_native_sell_uni_split"
            else point.cost_quote,
            legs=point.legs,
        )
