"""
callback_curve_router_detector.py - Shadow detector for generalized Curve routing.

The detector keeps the proven direction:
  Native final quote -> WETH, then sell WETH on AMMs.

For each candidate WETH size it treats all five Uniswap V3 WETH pools as one
routing surface, but every marginal output is normalized into the chosen final
quote token:
  - final-quote pools are counted directly;
  - opposite-quote pools are valued through Curve 3pool marginal conversion.

The route is still shadow-only: no firm quote, no calldata, no submission.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Optional, Sequence

from config.settings import CHUNK_SIZE_WETH, MAX_TRADE_SIZE_QUOTE
from feeds.curve_3pool import Curve3PoolQuoter, CurveQuote
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import (
    UniswapV3Monitor,
    _cross_tick,
    _make_routing_state,
    _preview_chunk,
)
from optimizer.callback_opportunity_detector import REFINE_MAX_POINTS
from optimizer.callback_router_detector import ROUTER_SIZE_GRID, RouterLeg


@dataclass
class CurveRouteOpportunity:
    final_quote_symbol: str
    opposite_quote_symbol: str
    size_weth: float
    estimated_profit_quote: float
    native_cost_quote: float
    same_quote_revenue: float
    opposite_quote_revenue: float
    curve_converted_revenue: float
    total_revenue_quote: float
    gas_cost_quote: float
    native_vwap: float
    final_vwap: float
    spread_bps: float
    opposite_fraction: float
    curve_quote: Optional[CurveQuote] = None
    same_legs: list[RouterLeg] = field(default_factory=list)
    opposite_legs: list[RouterLeg] = field(default_factory=list)

    @property
    def route_summary(self) -> str:
        parts: list[str] = []
        parts.extend(
            f"{leg.pool_name}:{leg.size_weth:.4f}W({leg.pct:.1f}%)"
            for leg in self.same_legs
            if leg.size_weth > 0
        )
        parts.extend(
            f"{leg.pool_name}:{leg.size_weth:.4f}W({leg.pct:.1f}%)->Curve"
            for leg in self.opposite_legs
            if leg.size_weth > 0
        )
        return " + ".join(parts) if parts else "<empty>"


@dataclass
class _CurveRoutePoint:
    size_weth: float
    profit_quote: float
    native_cost_quote: float
    same_quote_revenue: float
    opposite_quote_revenue: float
    curve_converted_revenue: float
    total_revenue_quote: float
    gas_cost_quote: float
    native_vwap: float
    final_vwap: float
    opposite_fraction: float
    curve_quote: Optional[CurveQuote]
    same_legs: list[RouterLeg]
    opposite_legs: list[RouterLeg]


@dataclass
class _CurveConversionTable:
    inputs: list[float]
    outputs: list[float]

    def output_at(self, amount_in: float) -> float:
        if amount_in <= 0:
            return 0.0
        if not self.inputs or not self.outputs:
            return 0.0
        if amount_in <= self.inputs[0]:
            return self.outputs[0] * amount_in / self.inputs[0] if self.inputs[0] > 0 else 0.0
        if amount_in >= self.inputs[-1]:
            if len(self.inputs) < 2:
                return self.outputs[-1]
            dx = self.inputs[-1] - self.inputs[-2]
            dy = self.outputs[-1] - self.outputs[-2]
            slope = dy / dx if dx > 0 else 0.0
            return self.outputs[-1] + (amount_in - self.inputs[-1]) * slope

        idx = bisect_left(self.inputs, amount_in)
        if idx < len(self.inputs) and self.inputs[idx] == amount_in:
            return self.outputs[idx]
        left_i = max(0, idx - 1)
        right_i = min(len(self.inputs) - 1, idx)
        x0, x1 = self.inputs[left_i], self.inputs[right_i]
        y0, y1 = self.outputs[left_i], self.outputs[right_i]
        if x1 <= x0:
            return y0
        return y0 + (amount_in - x0) * (y1 - y0) / (x1 - x0)

    def marginal(self, before: float, delta: float) -> float:
        if delta <= 0:
            return 0.0
        return self.output_at(before + delta) - self.output_at(before)


class CallbackCurveRouterDetector:
    """Find best Native vs five-pool Uniswap+Curve shadow route."""

    def __init__(
        self,
        native_client: NativeRFQClient,
        opposite_native_client: Optional[NativeRFQClient],
        same_quote_uni: UniswapV3Monitor,
        opposite_quote_uni: UniswapV3Monitor,
        curve: Curve3PoolQuoter,
        final_quote_symbol: str,
        opposite_quote_symbol: str,
        size_grid: Optional[list[float]] = None,
        split_fractions: Optional[Sequence[float]] = None,
        use_sampled_curve_rate: bool = True,
        sample_curve_amount: float = 100_000.0,
        chunk_size_weth: float = CHUNK_SIZE_WETH,
        curve_table_points: int = 96,
    ):
        self._native = native_client
        self._opposite_native = opposite_native_client or native_client
        self._same_uni = same_quote_uni
        self._opposite_uni = opposite_quote_uni
        self._curve = curve
        self.final_quote_symbol = final_quote_symbol.upper()
        self.opposite_quote_symbol = opposite_quote_symbol.upper()
        self._sizes = size_grid or ROUTER_SIZE_GRID
        # Kept for backward-compatible monitor args, but generalized routing no
        # longer uses coarse split fractions.
        self._split_fractions = split_fractions
        self._use_sampled_curve_rate = use_sampled_curve_rate
        self._sample_curve_amount = sample_curve_amount
        self._chunk_size_weth = max(float(chunk_size_weth), 0.000001)
        self._curve_table_points = max(8, int(curve_table_points))
        self._curve_table: Optional[_CurveConversionTable] = None
        self.last_best_candidate: Optional[CurveRouteOpportunity] = None

    def find_best_candidate(self, gas_cost_quote: float) -> Optional[CurveRouteOpportunity]:
        if (
            self._native.orderbook is None
            or self._opposite_native.orderbook is None
            or not self._same_uni.is_ready()
            or not self._opposite_uni.is_ready()
        ):
            self.last_best_candidate = None
            return None

        max_size_weth = self._max_size_weth()
        self._curve_table = self._build_curve_table(max_size_weth)
        best = self._find_best_point(gas_cost_quote, max_size_weth)
        if best and best.opposite_quote_revenue > 0:
            exact = self._exact_reprice(best)
            if exact is not None:
                best = exact
        self.last_best_candidate = self._to_opportunity(best) if best else None
        return self.last_best_candidate

    def opportunity_for_size(
        self,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[CurveRouteOpportunity]:
        """Quote a specific WETH size using the current Curve conversion table."""
        if (
            self._native.orderbook is None
            or self._opposite_native.orderbook is None
            or not self._same_uni.is_ready()
            or not self._opposite_uni.is_ready()
        ):
            return None
        size_weth = max(float(size_weth), 0.000001)
        max_size_weth = self._max_size_weth()
        if size_weth > max_size_weth:
            return None
        if self._curve_table is None:
            self._curve_table = self._build_curve_table(max_size_weth)
        point = self._quote_generalized_size(size_weth, gas_cost_quote)
        if point and point.opposite_quote_revenue > 0:
            exact = self._exact_reprice(point)
            if exact is not None:
                point = exact
        return self._to_opportunity(point) if point else None

    def _max_size_weth(self) -> float:
        spot = max(self._same_uni.get_spot_price(), self._opposite_uni.get_spot_price(), 1.0)
        max_size_by_quote = float(MAX_TRADE_SIZE_QUOTE) / spot
        max_grid = max(self._sizes) if self._sizes else 0.0
        return min(max_size_by_quote, max_grid)

    def _find_best_point(
        self,
        gas_cost_quote: float,
        max_size_weth: float,
    ) -> Optional[_CurveRoutePoint]:
        sizes = sorted({s for s in self._sizes if 0 < s <= max_size_weth})
        if not sizes:
            return None

        points, best = self._scan_sizes(sizes, gas_cost_quote)
        if not points:
            return None

        refine_sizes = self._refine_sizes_around_best(points, best, max_size_weth)
        if refine_sizes:
            _, refined = self._scan_sizes(refine_sizes, gas_cost_quote)
            if refined and (best is None or refined.profit_quote > best.profit_quote):
                best = refined
        return best

    def _scan_sizes(
        self,
        sizes: Sequence[float],
        gas_cost_quote: float,
    ) -> tuple[list[_CurveRoutePoint], Optional[_CurveRoutePoint]]:
        points: list[_CurveRoutePoint] = []
        best: Optional[_CurveRoutePoint] = None
        for size in sizes:
            point = self._quote_generalized_size(size, gas_cost_quote)
            if point is None:
                continue
            points.append(point)
            if best is None or point.profit_quote > best.profit_quote:
                best = point
        return points, best

    def _quote_generalized_size(
        self,
        size_weth: float,
        gas_cost_quote: float,
    ) -> Optional[_CurveRoutePoint]:
        routing_states = self._routing_states()
        if not routing_states:
            return None

        target_raw = int(size_weth * 1e18)
        chunk_raw = max(1, int(self._chunk_size_weth * 1e18))
        remaining_raw = target_raw
        same_revenue = 0.0
        opposite_revenue = 0.0
        same_weth_raw = 0
        opposite_weth_raw = 0
        alloc: dict[str, dict] = {
            rs["name"]: {
                "quote_symbol": rs["route_quote"],
                "address": rs["address"],
                "fee": rs["fee"],
                "weth_raw": 0,
                "quote_raw": 0,
            }
            for rs in routing_states
        }

        while remaining_raw > 0:
            chunk_remaining = min(chunk_raw, remaining_raw)
            while chunk_remaining > 0:
                best = None
                for rs in routing_states:
                    preview = _preview_chunk(rs, chunk_remaining, "bid")
                    if not preview or preview["weth_raw"] <= 0:
                        continue
                    quote_human = preview["usdt_raw"] / 1e6
                    if rs["route_quote"] == self.final_quote_symbol:
                        final_value = quote_human
                    else:
                        if self._curve_table is None:
                            continue
                        final_value = self._curve_table.marginal(opposite_revenue, quote_human)
                    if final_value <= 0:
                        continue
                    eff = final_value / preview["weth_raw"]
                    if best is None or eff > best[0]:
                        best = (eff, rs, preview, final_value, quote_human)

                if best is None:
                    return None

                _, rs, preview, final_value, quote_human = best
                fill_weth = int(preview["weth_raw"])
                if fill_weth <= 0:
                    return None

                name = rs["name"]
                alloc[name]["weth_raw"] += fill_weth
                alloc[name]["quote_raw"] += int(preview["usdt_raw"])

                if rs["route_quote"] == self.final_quote_symbol:
                    same_revenue += quote_human
                    same_weth_raw += fill_weth
                else:
                    opposite_revenue += quote_human
                    opposite_weth_raw += fill_weth

                rs["sqrtP"] = preview["sqrtP_new"]
                if preview["crossed"]:
                    _cross_tick(rs, preview["tick_next"])

                chunk_remaining -= fill_weth
                remaining_raw -= fill_weth
                if remaining_raw <= 0:
                    break

        same_legs, opposite_legs = self._legs_from_alloc(alloc, target_raw)
        same_weth = same_weth_raw / 1e18
        opposite_weth = opposite_weth_raw / 1e18
        final_native = self._native.get_vwap(same_weth, "ask") if same_weth > 0 else {"total_usdt": 0.0, "vwap": 0.0}
        opposite_native = (
            self._opposite_native.get_vwap(opposite_weth, "ask")
            if opposite_weth > 0
            else {"total_usdt": 0.0, "vwap": 0.0}
        )
        if final_native is None or opposite_native is None:
            return None
        final_native_cost = float(final_native["total_usdt"])
        opposite_native_cost = float(opposite_native["total_usdt"])
        same_profit = same_revenue - final_native_cost
        opposite_profit = opposite_revenue - opposite_native_cost
        curve_converted = (
            self._curve_table.output_at(opposite_profit)
            if self._curve_table and opposite_profit > 0
            else 0.0
        )
        total_revenue = same_profit + curve_converted
        profit = total_revenue - gas_cost_quote
        native_cost_display = final_native_cost
        if self._curve_table and opposite_native_cost > 0:
            native_cost_display += self._curve_table.output_at(opposite_native_cost)
        native_vwap = native_cost_display / size_weth if size_weth > 0 else 0.0
        final_vwap = total_revenue / size_weth if size_weth > 0 else 0.0
        return _CurveRoutePoint(
            size_weth=size_weth,
            profit_quote=profit,
            native_cost_quote=native_cost_display,
            same_quote_revenue=same_revenue,
            opposite_quote_revenue=opposite_revenue,
            curve_converted_revenue=curve_converted,
            total_revenue_quote=total_revenue,
            gas_cost_quote=gas_cost_quote,
            native_vwap=native_vwap,
            final_vwap=final_vwap,
            opposite_fraction=opposite_weth_raw / target_raw if target_raw > 0 else 0.0,
            curve_quote=None,
            same_legs=same_legs,
            opposite_legs=opposite_legs,
        )

    def _routing_states(self) -> list[dict]:
        states = []
        for ps in getattr(self._same_uni, "_pools", {}).values():
            rs = _make_routing_state(ps, "bid")
            rs["route_quote"] = self.final_quote_symbol
            states.append(rs)
        for ps in getattr(self._opposite_uni, "_pools", {}).values():
            rs = _make_routing_state(ps, "bid")
            rs["route_quote"] = self.opposite_quote_symbol
            states.append(rs)
        return states

    def _build_curve_table(self, max_size_weth: float) -> Optional[_CurveConversionTable]:
        if max_size_weth <= 0:
            return None
        max_spot = max(self._same_uni.get_spot_price(), self._opposite_uni.get_spot_price(), 1.0)
        max_input = max_size_weth * max_spot * 1.25
        points = self._curve_table_points
        amounts = [max_input * i / points for i in range(points + 1)]
        quotes = self._curve.quote_many(self.opposite_quote_symbol, self.final_quote_symbol, amounts)
        inputs: list[float] = []
        outputs: list[float] = []
        for amount, quote in zip(amounts, quotes):
            if quote is None:
                continue
            inputs.append(amount)
            outputs.append(quote.amount_out)
        if len(inputs) < 2:
            return None
        return _CurveConversionTable(inputs=inputs, outputs=outputs)

    def _exact_reprice(self, point: _CurveRoutePoint) -> Optional[_CurveRoutePoint]:
        same_weth = sum(leg.size_weth for leg in point.same_legs)
        opposite_weth = sum(leg.size_weth for leg in point.opposite_legs)
        final_native = self._native.get_vwap(same_weth, "ask") if same_weth > 0 else {"total_usdt": 0.0}
        opposite_native = (
            self._opposite_native.get_vwap(opposite_weth, "ask")
            if opposite_weth > 0
            else {"total_usdt": 0.0}
        )
        if final_native is None or opposite_native is None:
            return None
        final_native_cost = float(final_native["total_usdt"])
        opposite_native_cost = float(opposite_native["total_usdt"])
        same_profit = point.same_quote_revenue - final_native_cost
        opposite_profit = point.opposite_quote_revenue - opposite_native_cost
        if opposite_profit <= 0:
            total_revenue = same_profit
            profit = total_revenue - point.gas_cost_quote
            return _CurveRoutePoint(
                size_weth=point.size_weth,
                profit_quote=profit,
                native_cost_quote=point.native_cost_quote,
                same_quote_revenue=point.same_quote_revenue,
                opposite_quote_revenue=point.opposite_quote_revenue,
                curve_converted_revenue=0.0,
                total_revenue_quote=total_revenue,
                gas_cost_quote=point.gas_cost_quote,
                native_vwap=point.native_vwap,
                final_vwap=total_revenue / point.size_weth if point.size_weth > 0 else 0.0,
                opposite_fraction=point.opposite_fraction,
                curve_quote=None,
                same_legs=point.same_legs,
                opposite_legs=point.opposite_legs,
            )
        quote = self._curve.quote(
            self.opposite_quote_symbol,
            self.final_quote_symbol,
            opposite_profit,
        )
        if quote is None:
            return None
        total_revenue = same_profit + quote.amount_out
        profit = total_revenue - point.gas_cost_quote
        return _CurveRoutePoint(
            size_weth=point.size_weth,
            profit_quote=profit,
            native_cost_quote=point.native_cost_quote,
            same_quote_revenue=point.same_quote_revenue,
            opposite_quote_revenue=point.opposite_quote_revenue,
            curve_converted_revenue=quote.amount_out,
            total_revenue_quote=total_revenue,
            gas_cost_quote=point.gas_cost_quote,
            native_vwap=point.native_vwap,
            final_vwap=total_revenue / point.size_weth if point.size_weth > 0 else 0.0,
            opposite_fraction=point.opposite_fraction,
            curve_quote=quote,
            same_legs=point.same_legs,
            opposite_legs=point.opposite_legs,
        )

    def _legs_from_alloc(
        self,
        alloc: dict[str, dict],
        target_raw: int,
    ) -> tuple[list[RouterLeg], list[RouterLeg]]:
        same: list[RouterLeg] = []
        opposite: list[RouterLeg] = []
        for name, detail in alloc.items():
            weth_raw = int(detail["weth_raw"])
            if weth_raw <= 0:
                continue
            leg = RouterLeg(
                pool_name=name,
                pool_address=detail["address"],
                fee=int(detail["fee"]),
                size_weth=weth_raw / 1e18,
                quote_amount=int(detail["quote_raw"]) / 1e6,
                pct=weth_raw / target_raw * 100.0 if target_raw > 0 else 0.0,
            )
            if detail["quote_symbol"] == self.final_quote_symbol:
                same.append(leg)
            else:
                opposite.append(leg)
        return (
            sorted(same, key=lambda leg: leg.size_weth, reverse=True),
            sorted(opposite, key=lambda leg: leg.size_weth, reverse=True),
        )

    def _refine_sizes_around_best(
        self,
        coarse_points: Sequence[_CurveRoutePoint],
        best: Optional[_CurveRoutePoint],
        max_size_weth: float,
    ) -> list[float]:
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

        high = min(max_size_weth, high)
        if high <= low:
            return []

        step = (high - low) / REFINE_MAX_POINTS
        if step <= 0:
            return []

        sizes: list[float] = []
        size = low
        while size <= high + 1e-12:
            sizes.append(round(size, 8))
            size += step
        if sizes[-1] < high:
            sizes.append(round(high, 8))
        return sizes

    def _to_opportunity(self, point: _CurveRoutePoint) -> CurveRouteOpportunity:
        mid = (point.native_vwap + point.final_vwap) / 2 if point.native_vwap + point.final_vwap > 0 else 1.0
        spread_bps = abs(point.final_vwap - point.native_vwap) / mid * 10_000
        return CurveRouteOpportunity(
            final_quote_symbol=self.final_quote_symbol,
            opposite_quote_symbol=self.opposite_quote_symbol,
            size_weth=point.size_weth,
            estimated_profit_quote=point.profit_quote,
            native_cost_quote=point.native_cost_quote,
            same_quote_revenue=point.same_quote_revenue,
            opposite_quote_revenue=point.opposite_quote_revenue,
            curve_converted_revenue=point.curve_converted_revenue,
            total_revenue_quote=point.total_revenue_quote,
            gas_cost_quote=point.gas_cost_quote,
            native_vwap=point.native_vwap,
            final_vwap=point.final_vwap,
            spread_bps=spread_bps,
            opposite_fraction=point.opposite_fraction,
            curve_quote=point.curve_quote,
            same_legs=point.same_legs,
            opposite_legs=point.opposite_legs,
        )
