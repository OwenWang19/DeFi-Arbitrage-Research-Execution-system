"""
mev_calculator.py - Exact MEV profit calculation using firm quote + Uniswap 切割法.

Flow at execution time:
  1. OpportunityDetector.detect() found a candidate (orderbook-based estimate)
  2. Call get_firm_quote() → receive exact amountIn / amountOut from Native
  3. Call calculate_profit_exact() → compute real profit accounting for all costs
  4. If profit > MIN_PROFIT_USDT → hand off to executor

Why firm quote, not orderbook?
  - Orderbook: indicative price levels; good for screening and size estimation.
  - Firm quote: signed, on-chain-executable; the actual price you GET.
    amountOut is guaranteed (within the quote's expiry, ~15 s).
    This is the number that determines whether you profit or lose.

Why is this a convex optimisation problem?
  - Uniswap AMM cost function C(x) is CONVEX  (increasing marginal price impact)
  - Native revenue function R(x) from orderbook is CONCAVE (decreasing marginal price)
  - Profit P(x) = R(x) - C(x) * (1 + flash_premium) - gas  is CONCAVE
  - Maximising a concave function = convex optimisation → unique global maximum
  - In practice we use grid search over the orderbook (Phase 2) to find optimal x,
    then request exactly one firm quote at that x.
"""

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, Optional, Tuple

from config.settings import (
    MIN_PROFIT_USDT, AAVE_FLASH_PREMIUM_BPS, TOTAL_GAS_LIMIT,
    MAX_FIRM_QUOTE_AGE_MS, MIN_QUOTE_TTL_SECONDS,
    WETH_ADDRESS, USDT_ADDRESS, WETH_DECIMALS, USDT_DECIMALS,
)
from feeds.native_rfq import NativeRFQClient, FirmQuote
from feeds.uniswap_v3_pool import UniswapV3Monitor

logger = logging.getLogger(__name__)


# ─── Result dataclass ─────────────────────────────────────────────────────────

@dataclass
class ProfitResult:
    """
    Exact profit breakdown after firm-quote confirmation.

    All USDT amounts are human-readable (6-decimal basis, i.e. dollar-equivalent).
    All WETH amounts are human-readable (18-decimal basis).
    """
    direction:          str
    size_weth:          float

    # Native leg
    native_amount_in:   float   # USDT spent (buy_native) or WETH spent (buy_uni)
    native_amount_out:  float   # WETH received (buy_native) or USDT received (buy_uni)
    native_effective_price: float   # USDT/WETH effective price

    # Uniswap leg
    uni_amount_in:      float   # WETH sold (buy_native) or USDT spent (buy_uni)
    uni_amount_out:     float   # USDT received (buy_native) or WETH received (buy_uni)
    uni_effective_price: float  # USDT/WETH effective price (after fee)

    # Costs
    flash_loan_amount:  float   # USDT borrowed from Aave
    flash_premium_usdt: float   # Aave 0.05% fee
    gas_cost_usdt:      float   # estimated gas in USDT

    # Bottom line
    gross_profit_usdt:  float   # before gas
    net_profit_usdt:    float   # after all costs
    is_profitable:      bool

    # Metadata
    firm_quote_expiry:  int     # unix timestamp
    router:             str     # Native Router address

    # Per-pool WETH allocation from 切割法 (keyed by pool name: "0.01%", "0.05%", "0.3%")
    # Each entry: {weth, weth_raw, usdt, fee, pct}
    # Used by trade_executor to build poolAmounts for the on-chain call.
    uni_alloc_detail:   Dict    = field(default_factory=dict)


# ─── Calculator ───────────────────────────────────────────────────────────────

class MEVCalculator:
    def __init__(
        self,
        native_client: NativeRFQClient,
        uni_monitor:   UniswapV3Monitor,
    ):
        self._native = native_client
        self._uni    = uni_monitor

    # ── Gas cost helper ───────────────────────────────────────────────────────

    @staticmethod
    def estimate_gas_cost_usdt(gas_price_gwei: float, eth_price_usdt: float) -> float:
        """
        Gas cost in USDT for the configured execution bundle.
        Includes QuoteProof.proveQuote() gas when QUOTE_PROOF_CONTRACT_ADDRESS
        is set to a valid address.
        """
        gas_eth = TOTAL_GAS_LIMIT * gas_price_gwei * 1e-9
        return gas_eth * eth_price_usdt

    # ── Core profit calculation ───────────────────────────────────────────────

    def calculate_profit_exact(
        self,
        direction:      str,
        firm_quote:     FirmQuote,
        gas_price_gwei: float,
        eth_price_usdt: Optional[float] = None,
    ) -> ProfitResult:
        """
        Calculate exact net profit using firm quote + Uniswap 切割法.

        direction = 'buy_native_sell_uni':
          - firm_quote: token_in=USDT, token_out=WETH
          - amountIn  = USDT we send to Native
          - amountOut = WETH we receive from Native
          - Then sell amountOut WETH on Uniswap → get USDT
          - Profit = uni_usdt_out - native_usdt_in - flash_premium - gas

        direction = 'buy_uni_sell_native':
          - firm_quote: token_in=WETH, token_out=USDT
          - amountIn  = WETH we send to Native
          - amountOut = USDT we receive from Native
          - Need amountIn WETH → buy it on Uniswap first (ask side)
          - Profit = native_usdt_out - uni_usdt_spent - flash_premium - gas
        """
        # ETH price: use Uniswap spot if not provided
        if eth_price_usdt is None:
            eth_price_usdt = self._uni.get_spot_price()

        gas_cost = self.estimate_gas_cost_usdt(gas_price_gwei, eth_price_usdt)

        if direction == "buy_native_sell_uni":
            return self._calc_buy_native_sell_uni(firm_quote, gas_cost)
        elif direction == "buy_uni_sell_native":
            return self._calc_buy_uni_sell_native(firm_quote, gas_cost)
        else:
            raise ValueError(f"Unknown direction: {direction!r}")

    def _calc_buy_native_sell_uni(
        self, fq: FirmQuote, gas_cost_usdt: float
    ) -> ProfitResult:
        """
        Flash loan USDT → buy WETH on Native → sell WETH on Uniswap.

        fq.token_in  = USDT  (we spend this)
        fq.token_out = WETH  (we receive this from Native)
        """
        usdt_to_native   = fq.amount_in_human    # USDT sent to Native
        weth_from_native = fq.amount_out_human   # WETH received from Native

        # Sell weth_from_native WETH on Uniswap (bid side, sell WETH get USDT)
        uni_result = self._uni.get_vwap(weth_from_native, "bid")
        if uni_result is None:
            # Uniswap cannot fill → no profit possible
            return self._zero_result("buy_native_sell_uni", weth_from_native, fq)

        usdt_from_uni = uni_result["total_usdt"]

        # Flash loan amount = USDT needed for Native leg
        flash_amount  = usdt_to_native
        flash_premium = flash_amount * AAVE_FLASH_PREMIUM_BPS / 10_000

        gross_profit = usdt_from_uni - usdt_to_native
        net_profit   = gross_profit - flash_premium - gas_cost_usdt

        native_eff_price = usdt_to_native   / weth_from_native if weth_from_native > 0 else 0
        uni_eff_price    = usdt_from_uni    / weth_from_native if weth_from_native > 0 else 0

        return ProfitResult(
            direction="buy_native_sell_uni",
            size_weth=weth_from_native,
            native_amount_in=usdt_to_native,
            native_amount_out=weth_from_native,
            native_effective_price=native_eff_price,
            uni_amount_in=weth_from_native,
            uni_amount_out=usdt_from_uni,
            uni_effective_price=uni_eff_price,
            flash_loan_amount=flash_amount,
            flash_premium_usdt=flash_premium,
            gas_cost_usdt=gas_cost_usdt,
            gross_profit_usdt=gross_profit,
            net_profit_usdt=net_profit,
            is_profitable=net_profit >= float(MIN_PROFIT_USDT),
            firm_quote_expiry=fq.expiry,
            router=fq.router,
            uni_alloc_detail=uni_result.get("alloc_detail", {}),
        )

    def _calc_buy_uni_sell_native(
        self, fq: FirmQuote, gas_cost_usdt: float
    ) -> ProfitResult:
        """
        Flash loan USDT → buy WETH on Uniswap → sell WETH to Native.

        fq.token_in  = WETH  (we send this to Native; we need to buy it on Uniswap first)
        fq.token_out = USDT  (we receive this from Native)
        """
        weth_to_native    = fq.amount_in_human    # WETH we send to Native
        usdt_from_native  = fq.amount_out_human   # USDT we receive from Native

        # Buy weth_to_native WETH on Uniswap (ask side, spend USDT get WETH)
        uni_result = self._uni.get_vwap(weth_to_native, "ask")
        if uni_result is None:
            return self._zero_result("buy_uni_sell_native", weth_to_native, fq)

        usdt_to_uni = uni_result["total_usdt"]

        # Flash loan amount = USDT needed for Uniswap leg
        flash_amount  = usdt_to_uni
        flash_premium = flash_amount * AAVE_FLASH_PREMIUM_BPS / 10_000

        gross_profit = usdt_from_native - usdt_to_uni
        net_profit   = gross_profit - flash_premium - gas_cost_usdt

        native_eff_price = usdt_from_native / weth_to_native if weth_to_native > 0 else 0
        uni_eff_price    = usdt_to_uni      / weth_to_native if weth_to_native > 0 else 0

        return ProfitResult(
            direction="buy_uni_sell_native",
            size_weth=weth_to_native,
            native_amount_in=weth_to_native,
            native_amount_out=usdt_from_native,
            native_effective_price=native_eff_price,
            uni_amount_in=usdt_to_uni,
            uni_amount_out=weth_to_native,
            uni_effective_price=uni_eff_price,
            flash_loan_amount=flash_amount,
            flash_premium_usdt=flash_premium,
            gas_cost_usdt=gas_cost_usdt,
            gross_profit_usdt=gross_profit,
            net_profit_usdt=net_profit,
            is_profitable=net_profit >= float(MIN_PROFIT_USDT),
            firm_quote_expiry=fq.expiry,
            router=fq.router,
            uni_alloc_detail=uni_result.get("alloc_detail", {}),
        )

    # ── Full pipeline: find opportunity → fetch firm quote → confirm profit ───

    async def evaluate(
        self,
        direction:      str,
        size_weth:      float,
        taker:          str,
        gas_price_gwei: float,
    ) -> Optional[Tuple[ProfitResult, FirmQuote]]:
        """
        High-level method called from the execution pipeline:
          1. Determine token_in / token_out from direction + size_weth
          2. Fetch firm quote from Native
          3. Compute exact profit using calculate_profit_exact()
          4. Return ProfitResult (caller decides whether to execute)

        Returns None if firm-quote fetch fails.
        """
        try:
            token_in, token_out, amount_raw = self._direction_to_quote_params(
                direction, size_weth
            )
            fq = await self._native.get_firm_quote(token_in, token_out, amount_raw, taker)
        except Exception as e:
            logger.warning(f"Firm quote fetch failed: {e}")
            return None

        now = time.time()
        age_ms = (now - fq.fetched_at) * 1000
        ttl_seconds = fq.expiry - int(now) if fq.expiry > 0 else 0

        if age_ms > MAX_FIRM_QUOTE_AGE_MS:
            logger.warning(
                f"Firm quote too old before profit calculation: age={age_ms:.0f}ms"
            )
            return None

        # Check quote hasn't already expired (should have ~15s window)
        if fq.expiry > 0 and int(now) >= fq.expiry:
            logger.warning("Firm quote expired before profit calculation")
            return None
        if fq.expiry > 0 and ttl_seconds < MIN_QUOTE_TTL_SECONDS:
            logger.warning(
                f"Firm quote TTL too short before execution: ttl={ttl_seconds}s"
            )
            return None

        result = self.calculate_profit_exact(direction, fq, gas_price_gwei)

        logger.info(
            f"[{direction}] size={size_weth:.2f}W "
            f"native={result.native_effective_price:.2f} "
            f"uni={result.uni_effective_price:.2f} "
            f"gross=${result.gross_profit_usdt:.2f} "
            f"net=${result.net_profit_usdt:.2f} "
            f"profitable={result.is_profitable}"
        )
        return result, fq

    def _direction_to_quote_params(
        self, direction: str, size_weth: float
    ) -> Tuple[str, str, int]:
        """
        Map direction + size to (token_in, token_out, amount_raw).

        Native firm-quote convention:
          amount = how much token_in you are SENDING (exact input).
          Response returns amountIn (same) and amountOut (what you receive).

        buy_native_sell_uni  (spend USDT → receive WETH from Native):
          token_in = USDT
          amount   = USDT to spend  ← estimated from orderbook VWAP
          (We don't know exact USDT needed for size_weth, so we use the
           orderbook buy-WETH VWAP as the best estimate. The actual
           amountOut WETH from the firm quote is what we sell on Uniswap.)

        buy_uni_sell_native  (send WETH → receive USDT from Native):
          token_in = WETH
          amount   = WETH to send  ← exactly size_weth
        """
        if direction == "buy_native_sell_uni":
            # Estimate USDT needed via orderbook VWAP
            native_result = self._native.get_vwap(size_weth, "ask")
            if native_result is None:
                raise ValueError(f"Native orderbook cannot fill {size_weth} WETH ask")
            usdt_amount_raw = int(native_result["total_usdt"] * 10 ** USDT_DECIMALS)
            return USDT_ADDRESS, WETH_ADDRESS, usdt_amount_raw

        elif direction == "buy_uni_sell_native":
            weth_raw = int(size_weth * 10 ** WETH_DECIMALS)
            return WETH_ADDRESS, USDT_ADDRESS, weth_raw

        else:
            raise ValueError(f"Unknown direction: {direction!r}")

    @staticmethod
    def _zero_result(direction: str, size_weth: float, fq: FirmQuote) -> ProfitResult:
        return ProfitResult(
            direction=direction, size_weth=size_weth,
            native_amount_in=0, native_amount_out=0, native_effective_price=0,
            uni_amount_in=0, uni_amount_out=0, uni_effective_price=0,
            flash_loan_amount=0, flash_premium_usdt=0, gas_cost_usdt=0,
            gross_profit_usdt=0, net_profit_usdt=0, is_profitable=False,
            firm_quote_expiry=fq.expiry, router=fq.router,
        )
