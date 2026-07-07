"""
opportunity_detector.py - Two-phase arbitrage opportunity detection.

Phase 1 (fast, every tick):
  Compare Native orderbook best price vs Uniswap spot price.
  If spread < MIN_SPREAD_BPS: skip. Cost: ~0 ms (in-memory).

Phase 2 (on trigger, ~50 ms):
  Compute exact VWAP at candidate trade sizes using:
    - Native orderbook levels (no API call needed, already cached)
    - Uniswap 切割法 (in-memory simulation)
  Find the size where marginal sell revenue no longer beats marginal buy cost
  after flash-loan premium, then refine near that point.
  Cost: pure computation, no network calls.

Phase 3 (at execution):
  Request one firm quote for the optimal size (in mev_calculator.py).
  Compute exact profit from firm amountIn/amountOut vs Uniswap 切割法.
"""

import logging
from dataclasses import dataclass
from typing import List, Optional, Sequence

from config.settings import (
    MIN_PROFIT_USDT, MIN_TRADE_SIZE_WETH, MAX_TRADE_SIZE_USDT,
    AAVE_FLASH_PREMIUM_BPS,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)

# Minimum spread to bother with Phase 2 (covers flash premium + gas headroom)
MIN_SCREEN_SPREAD_BPS: float = 5.0

# Coarse sizes for marginal search (WETH).  We refine near the best/crossing
# interval, so this list should cover scale changes rather than every size.
DEFAULT_SIZE_GRID: List[float] = [0.5, 1, 2, 5, 10, 20, 50, 100, 200]

# Keep refinement bounded: Uniswap VWAP simulation reroutes from scratch for
# each probed size, so we sample the local interval instead of sweeping every
# 0.01 WETH chunk.
REFINE_MAX_POINTS: int = 24
REFINE_MIN_STEP_WETH: float = 0.25


# ─── Opportunity result dataclass ─────────────────────────────────────────────

@dataclass
class Opportunity:
    """
    Detected arbitrage opportunity.

    direction:
      'buy_native_sell_uni'  → buy WETH cheaply on Native, sell on Uniswap
      'buy_uni_sell_native'  → buy WETH cheaply on Uniswap, sell to Native

    estimated_profit_usdt is based on orderbook VWAP (not firm quote).
    Actual profit is confirmed in mev_calculator after firm-quote fetch.
    """
    direction:              str
    size_weth:              float    # optimal trade size
    estimated_profit_usdt:  float
    native_vwap:            float    # USDT/WETH effective price on Native
    uni_vwap:               float    # USDT/WETH effective price on Uniswap
    spread_bps:             float    # (native_vwap - uni_vwap) / mid * 10000


@dataclass
class _QuotePoint:
    """Internal quote/profit snapshot at one candidate trade size."""
    size_weth:    float
    cost_usdt:    float
    revenue_usdt: float
    profit_usdt:  float
    native_vwap:  float
    uni_vwap:     float


# ─── Detector ─────────────────────────────────────────────────────────────────

class OpportunityDetector:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor:   UniswapV3Monitor,
        size_grid:     Optional[List[float]] = None,
    ):
        self._native  = native_client
        self._uni     = uni_monitor
        self._sizes   = size_grid or DEFAULT_SIZE_GRID

    # ── Phase 1: fast screen ──────────────────────────────────────────────────

    def quick_screen(self) -> Optional[str]:
        """
        Returns detected direction ('buy_native_sell_uni' | 'buy_uni_sell_native')
        or None if no obvious spread.  Uses only in-memory cached data.
        """
        ob = self._native.orderbook
        if ob is None or not self._uni.is_ready():
            return None

        uni_spot   = self._uni.get_spot_price()   # mid-price USDT/WETH
        native_bid = ob.best_sell_price()          # highest price Native pays for WETH
        native_ask = ob.best_buy_price()           # lowest  price to buy WETH from Native

        if uni_spot <= 0 or native_bid <= 0 or native_ask <= 0:
            return None

        # Direction A: buy on Native (ask), sell on Uniswap (above Native ask)
        spread_a_bps = (uni_spot - native_ask) / uni_spot * 10_000
        # Direction B: buy on Uniswap (below Native bid), sell to Native
        spread_b_bps = (native_bid - uni_spot) / uni_spot * 10_000

        if spread_a_bps > MIN_SCREEN_SPREAD_BPS:
            logger.debug(f"Screen A: Uni={uni_spot:.2f} > Native_ask={native_ask:.2f} "
                         f"spread={spread_a_bps:.1f}bps")
            return "buy_native_sell_uni"

        if spread_b_bps > MIN_SCREEN_SPREAD_BPS:
            logger.debug(f"Screen B: Native_bid={native_bid:.2f} > Uni={uni_spot:.2f} "
                         f"spread={spread_b_bps:.1f}bps")
            return "buy_uni_sell_native"

        return None

    # ── Phase 2: size optimisation ────────────────────────────────────────────

    def find_best_opportunity(
        self,
        direction: str,
        gas_cost_usdt: float,
    ) -> Optional[Opportunity]:
        """
        Marginal-search over candidate sizes.  Uses orderbook VWAP + Uniswap
        切割法 to estimate profit at each size.

        The economic stopping rule is:

            marginal sell price ~= marginal buy cost * (1 + flash_fee_rate)

        Once the next interval's marginal profit turns non-positive, adding
        more size should reduce total profit under the usual concavity
        assumption.  We then refine around that interval and return the most
        profitable Opportunity, or None if no size clears MIN_PROFIT_USDT.

        This is pure in-memory computation; the Native firm quote is fetched
        later in mev_calculator.py.
        """
        best = self._find_best_quote_point(direction, gas_cost_usdt)

        if best is None or best.profit_usdt <= float(MIN_PROFIT_USDT):
            return None

        return self._to_opportunity(direction, best)

    def _find_best_quote_point(
        self,
        direction: str,
        gas_cost_usdt: float,
    ) -> Optional[_QuotePoint]:
        ob = self._native.orderbook
        if ob is None:
            return None

        max_size_weth = float(MAX_TRADE_SIZE_USDT) / max(self._uni.get_spot_price(), 1.0)
        coarse_sizes = self._candidate_sizes(max_size_weth)
        if not coarse_sizes:
            return None

        coarse_points, best = self._scan_sizes(direction, coarse_sizes, gas_cost_usdt)
        if not coarse_points:
            return None

        refine_sizes = self._refine_sizes_around_best(coarse_points, best, max_size_weth)
        if refine_sizes:
            _, refined_best = self._scan_sizes(direction, refine_sizes, gas_cost_usdt)
            if refined_best and (
                best is None or refined_best.profit_usdt > best.profit_usdt
            ):
                best = refined_best

        return best

    def diagnose(self, gas_cost_usdt: float) -> dict:
        """
        Return a human-readable detector snapshot for watch logs.
        This uses the same screening and size search as detect().
        """
        ob = self._native.orderbook
        if ob is None:
            return {"reason": "native_orderbook_not_ready", "opportunity": None}
        if not self._uni.is_ready():
            return {"reason": "uniswap_not_ready", "opportunity": None}

        uni_spot = self._uni.get_spot_price()
        native_bid = ob.best_sell_price()
        native_ask = ob.best_buy_price()
        snapshot = {
            "uni_spot": uni_spot,
            "native_bid": native_bid,
            "native_ask": native_ask,
            "gas_cost_usdt": gas_cost_usdt,
            "min_screen_spread_bps": MIN_SCREEN_SPREAD_BPS,
            "min_profit_usdt": float(MIN_PROFIT_USDT),
            "opportunity": None,
        }

        if uni_spot <= 0 or native_bid <= 0 or native_ask <= 0:
            snapshot["reason"] = "invalid_price_or_missing_native_side"
            return snapshot

        spread_a_bps = (uni_spot - native_ask) / uni_spot * 10_000
        spread_b_bps = (native_bid - uni_spot) / uni_spot * 10_000
        snapshot["spread_a_bps"] = spread_a_bps
        snapshot["spread_b_bps"] = spread_b_bps

        direction = None
        if spread_a_bps > MIN_SCREEN_SPREAD_BPS:
            direction = "buy_native_sell_uni"
        elif spread_b_bps > MIN_SCREEN_SPREAD_BPS:
            direction = "buy_uni_sell_native"

        if direction is None:
            snapshot["reason"] = "spread_below_threshold"
            return snapshot

        snapshot["screen_direction"] = direction
        best = self._find_best_quote_point(direction, gas_cost_usdt)
        if best is None:
            snapshot["reason"] = "no_liquidity_for_candidate_sizes"
            return snapshot

        snapshot["best_size_weth"] = best.size_weth
        snapshot["best_profit_usdt"] = best.profit_usdt
        snapshot["best_native_vwap"] = best.native_vwap
        snapshot["best_uni_vwap"] = best.uni_vwap

        if best.profit_usdt <= float(MIN_PROFIT_USDT):
            snapshot["reason"] = "profit_below_threshold"
            return snapshot

        opp = self._to_opportunity(direction, best)
        snapshot["reason"] = "opportunity"
        snapshot["opportunity"] = opp
        return snapshot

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
        gas_cost_usdt: float,
    ) -> tuple[List[_QuotePoint], Optional[_QuotePoint]]:
        points: List[_QuotePoint] = []
        best: Optional[_QuotePoint] = None

        for size in sizes:
            point = self._quote_point(direction, size, gas_cost_usdt)
            if point is None:
                break

            if best is None or point.profit_usdt > best.profit_usdt:
                best = point

            if points:
                prev = points[-1]
                marginal_profit = self._marginal_profit(prev, point)
                marginal_sell, marginal_buy = self._marginal_prices(prev, point)
                logger.debug(
                    f"Marginal [{direction}] {prev.size_weth:.4f}->{point.size_weth:.4f}W "
                    f"sell={marginal_sell:.2f} buy={marginal_buy:.2f} "
                    f"marginal_profit=${marginal_profit:.2f}"
                )
                points.append(point)
                if marginal_profit <= 0:
                    break
            else:
                points.append(point)

        return points, best

    def _refine_sizes_around_best(
        self,
        coarse_points: Sequence[_QuotePoint],
        best: Optional[_QuotePoint],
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

        low_idx = max(0, best_idx - 1)
        high_idx = min(len(coarse_points) - 1, best_idx + 1)
        low = max(float(MIN_TRADE_SIZE_WETH), coarse_points[low_idx].size_weth)
        high = min(max_size_weth, coarse_points[high_idx].size_weth)
        if high <= low:
            return []

        step = max(REFINE_MIN_STEP_WETH, (high - low) / REFINE_MAX_POINTS)
        sizes: List[float] = []
        size = low
        while size <= high + 1e-12:
            sizes.append(round(size, 8))
            size += step
        if sizes[-1] < high:
            sizes.append(round(high, 8))
        return sizes

    def _quote_point(
        self,
        direction: str,
        size_weth: float,
        gas_cost_usdt: float,
    ) -> Optional[_QuotePoint]:
        result = self._quote_cost_revenue(direction, size_weth)
        if result is None:
            return None
        cost_usdt, revenue_usdt, native_vwap, uni_vwap = result
        premium = cost_usdt * AAVE_FLASH_PREMIUM_BPS / 10_000
        profit = revenue_usdt - cost_usdt - premium - gas_cost_usdt
        return _QuotePoint(
            size_weth=size_weth,
            cost_usdt=cost_usdt,
            revenue_usdt=revenue_usdt,
            profit_usdt=profit,
            native_vwap=native_vwap,
            uni_vwap=uni_vwap,
        )

    def _quote_cost_revenue(self, direction: str, size_weth: float):
        """
        Return (buy_cost_usdt, sell_revenue_usdt, native_vwap, uni_vwap).
        Cost is the USDT flash-loan principal; revenue is the USDT received
        from the sell leg.
        """
        if direction == "buy_native_sell_uni":
            native_result = self._native.get_vwap(size_weth, "ask")
            uni_result = self._uni.get_vwap(size_weth, "bid")
            if native_result is None or uni_result is None:
                return None
            return (
                native_result["total_usdt"],
                uni_result["total_usdt"],
                native_result["vwap"],
                uni_result["vwap"],
            )

        if direction == "buy_uni_sell_native":
            uni_result = self._uni.get_vwap(size_weth, "ask")
            native_result = self._native.get_vwap(size_weth, "bid")
            if native_result is None or uni_result is None:
                return None
            return (
                uni_result["total_usdt"],
                native_result["total_usdt"],
                native_result["vwap"],
                uni_result["vwap"],
            )

        return None

    @staticmethod
    def _marginal_profit(prev: _QuotePoint, curr: _QuotePoint) -> float:
        delta_revenue = curr.revenue_usdt - prev.revenue_usdt
        delta_cost = curr.cost_usdt - prev.cost_usdt
        premium_rate = AAVE_FLASH_PREMIUM_BPS / 10_000
        return delta_revenue - delta_cost * (1 + premium_rate)

    @staticmethod
    def _marginal_prices(prev: _QuotePoint, curr: _QuotePoint) -> tuple[float, float]:
        delta_size = curr.size_weth - prev.size_weth
        if delta_size <= 0:
            return 0.0, 0.0
        return (
            (curr.revenue_usdt - prev.revenue_usdt) / delta_size,
            (curr.cost_usdt - prev.cost_usdt) / delta_size,
        )

    @staticmethod
    def _to_opportunity(direction: str, point: _QuotePoint) -> Opportunity:
        mid = (
            (point.native_vwap + point.uni_vwap) / 2
            if (point.native_vwap + point.uni_vwap) > 0
            else 1
        )
        spread_bps = abs(point.native_vwap - point.uni_vwap) / mid * 10_000
        return Opportunity(
            direction=direction,
            size_weth=point.size_weth,
            estimated_profit_usdt=point.profit_usdt,
            native_vwap=point.native_vwap,
            uni_vwap=point.uni_vwap,
            spread_bps=spread_bps,
        )

    def _estimate_profit(
        self,
        direction: str,
        size_weth: float,
        gas_cost_usdt: float,
    ):
        """
        Returns (estimated_profit_usdt, native_vwap, uni_vwap) or (None, None, None).

        direction='buy_native_sell_uni':
          Flash loan USDT → buy WETH on Native (ask) → sell WETH on Uniswap (bid)
          profit = uni_usdt_received - native_usdt_spent - flash_premium - gas

        direction='buy_uni_sell_native':
          Flash loan USDT → buy WETH on Uniswap (ask) → sell WETH to Native (bid)
          profit = native_usdt_received - uni_usdt_spent - flash_premium - gas
        """
        point = self._quote_point(direction, size_weth, gas_cost_usdt)
        if point is None:
            return None, None, None
        return point.profit_usdt, point.native_vwap, point.uni_vwap

    # ── Combined entry point ──────────────────────────────────────────────────

    def detect(self, gas_cost_usdt: float) -> Optional[Opportunity]:
        """
        Full detection pipeline:
          Phase 1 → quick_screen()          (in-memory, ~0 ms)
          Phase 2 → find_best_opportunity() (in-memory, ~1 ms)

        Returns best Opportunity or None.
        """
        direction = self.quick_screen()
        if direction is None:
            return None

        opp = self.find_best_opportunity(direction, gas_cost_usdt)
        if opp:
            logger.info(
                f"Opportunity [{opp.direction}] "
                f"size={opp.size_weth:.4f}WETH "
                f"est_profit=${opp.estimated_profit_usdt:.2f} "
                f"spread={opp.spread_bps:.1f}bps"
            )
        return opp
