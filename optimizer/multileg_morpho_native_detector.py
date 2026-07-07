"""
multileg_morpho_native_detector.py
==================================

Shadow detector for the independent multi-leg Morpho + Native arbitrage line.

Thesis (see docs/strategies/multileg-morpho-native.md): instead of waiting for
one pool to be obviously mispriced, chain together several *small* edges:

    cheap stable conversion  ->  low-slippage PSM USDC/DAI  ->  buy WETH cheap
    ->  sell WETH dear into Native PMM / CreditVault depth.

This module implements a bounded **Template-Family Search** (not an unconstrained
graph search). Two families, each with controlled variants:

  Template Family A  (Native is the final WETH outlet):
    stable in -> (LI.FI / DexAggregator stable path) -> optional PSM USDC/DAI
              -> DAI/WETH via Uni V3 / V4 / aggregator
              -> Native WETH -> USDT/USDC  (required major leg)

  Template Family AN (Native-anchored hot path):
    lock Native firm quote WETH -> stable first
              -> buy the locked WETH amount through aggregator/AMM
              -> execute locked Native calldata

  Template Family AR (reverse WETH-borrow hot path):
    borrow WETH -> sell WETH through aggregator for stable
                -> buy WETH back through Native / CreditVault
                -> repay WETH, keep stable/WETH surplus

  Template Family NW (Native-first WETH-borrow mirror):
    borrow WETH -> Native sells WETH for USDC
                -> OKX/DexAggregator buys WETH back with all USDC
                -> repay WETH, keep WETH surplus

  Template Family NU (Native-first USDC-borrow mirror):
    borrow USDC -> Native buys WETH with all USDC
                -> OKX/DexAggregator sells WETH back for USDC
                -> repay USDC, keep USDC surplus

  Template Family B  (Native acquires WETH, Uni exits):
    stable in -> Native / CreditVault buys WETH
              -> Uni V3 / V4 / aggregator sells WETH
              -> stable out

Guardrails baked in here:
  * Native is a REQUIRED major leg in every candidate of both families.
  * SHADOW ONLY. This file never builds a live transaction and never submits.
    It produces ranked candidates + CSV/JSONL diagnostics for the executor.
  * Quote adapters degrade gracefully: an adapter that cannot *safely* produce
    a quote/calldata yet is reported as disabled with a reason, rather than
    guessing unsafe calldata.
  * An `offline` synthetic pricing model lets the whole pipeline run end-to-end
    with no network access, so the framework can be validated immediately.

It deliberately does NOT import or mutate the live callback router, curve
router, or aggregator strategy. It only reuses read-only token metadata from
config.settings.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger("multileg_detector")

# ─── Token registry ──────────────────────────────────────────────────────────
# Canonical mainnet addresses (verified against Etherscan / official docs).
# Defined locally so the SHADOW detector runs with NO secrets / no .env: it must
# never require a private key or RPC just to enumerate candidates.
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
USDT_ADDRESS = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
DAI_ADDRESS = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
WETH_ADDRESS = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"

TOKENS: dict[str, dict] = {
    "USDC": {"address": USDC_ADDRESS, "decimals": 6},
    "USDT": {"address": USDT_ADDRESS, "decimals": 6},
    "DAI": {"address": DAI_ADDRESS, "decimals": 18},
    "WETH": {"address": WETH_ADDRESS, "decimals": 18},
}
ADDR_TO_SYMBOL = {v["address"].lower(): k for k, v in TOKENS.items()}

# ─── Venue addresses (confirmed from official docs / Etherscan) ──────────────
VENUES: dict[str, str] = {
    "MORPHO_BLUE": "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb",
    "LIFI_DIAMOND": "0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE",
    "LITE_PSM_USDC": "0xf6e72Db5454dd049d0788e411b06CfAF16853042",
    "LITE_PSM_USDC_POCKET": "0x37305B1cD40574E4C5Ce33f8e8306Be057fD7341",
    "UNIV3_ROUTER": "0xE592427A0AEce92De3Edee1F18E0157C05861564",
    "UNIV3_ROUTER02": "0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45",
    "UNIV3_QUOTER_V2": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e",
    "UNIV4_POOL_MANAGER": "0x000000000004444c5dc75cB358380D2e3dE08A90",
    "ONEINCH_V6": "0x111111125421cA6dc452d289314280a0f8842A65",
    "ZEROX_ALLOWANCE_HOLDER": "0x0000000000001fF3684f28c67538d4D072C22734",
    "OKX_ROUTER": "0x5E1f62Dac767b0491e3CE72469C217365D5B48cC",
    "OKX_DEX_ROUTER": "0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
    "OKX_TOKEN_APPROVE": "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
    # Native router target is taken from the firm-quote response at exec time.
    "NATIVE_ROUTER": os.environ.get("NATIVE_ROUTER_ADDRESS", ""),
}

DEFAULT_SIZE_GRID_USDC = [5_000.0, 10_000.0, 25_000.0, 50_000.0, 100_000.0, 200_000.0]
DEFAULT_UNIV3_FEES = [500, 3000, 10000]
EXECUTOR_BUILDER_VENUES = {"DexAggregator", "LitePSM", "Native", "UniV3"}
FAMILY_A_BUY_SHAPES = ("UNIV3_WETH", "AGG_WETH")
ROUTE_POLICY_SHADOW = "shadow"
ROUTE_POLICY_HOT = "hot"
NATIVE_ROUTE_BLOCKED_ADDRESSES = {
    "0xc419e67388df0c0cfad15584fc5fc7e67a234c17",
    "0x5d1a34369686ae59ac97ae4e1df5635ffda9ee7c",
    "0x8a2ddc0461fcf96f81a05529bed540d4f1eb2a00",
    "0xa540ec8c73322200d68e1b86c471a5c850854f22",
    "0xe3d41d19564922c9952f692c5dd0563030f5f2ef",
}
NATIVE_ROUTE_BLOCKED_LABELS = {
    "native",
    "native.org",
    "native orderflow",
    "native rfq",
    "native credit",
    "native vault",
}
AGGREGATOR_DENIED_DEX_PATTERNS = tuple(
    "".join(ch for ch in raw.strip().lower() if ch.isalnum())
    for raw in os.environ.get(
        "MULTILEG_DENIED_AGG_DEX_PATTERNS",
        os.environ.get("OKX_DENY_DEX_NAME_PATTERNS", "euler"),
    ).split(",")
    if raw.strip()
)

WEI_PER_GWEI = 1_000_000_000

_UNIV3_QUOTER_V2_ABI = [
    {
        "inputs": [
            {
                "components": [
                    {"internalType": "address", "name": "tokenIn", "type": "address"},
                    {"internalType": "address", "name": "tokenOut", "type": "address"},
                    {"internalType": "uint256", "name": "amountIn", "type": "uint256"},
                    {"internalType": "uint24", "name": "fee", "type": "uint24"},
                    {"internalType": "uint160", "name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
                "internalType": "struct IQuoterV2.QuoteExactInputSingleParams",
                "name": "params",
                "type": "tuple",
            }
        ],
        "name": "quoteExactInputSingle",
        "outputs": [
            {"internalType": "uint256", "name": "amountOut", "type": "uint256"},
            {"internalType": "uint160", "name": "sqrtPriceX96After", "type": "uint160"},
            {"internalType": "uint32", "name": "initializedTicksCrossed", "type": "uint32"},
            {"internalType": "uint256", "name": "gasEstimate", "type": "uint256"},
        ],
        "stateMutability": "nonpayable",
        "type": "function",
    }
]

_PSM_FEE_ABI = [
    {
        "inputs": [],
        "name": "tin",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "tout",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
]


# ─── Data classes ────────────────────────────────────────────────────────────

@dataclass
class LegQuote:
    """A single leg's pricing + (optionally) executable calldata metadata."""
    venue: str
    token_in: str            # symbol
    token_out: str           # symbol
    amount_in_raw: int
    amount_out_raw: int
    fee_bps: float = 0.0
    source: str = "offline"  # 'offline' | 'live' | 'stub'
    fetched_at: float = 0.0
    # Execution metadata (only present when an adapter can build calldata safely)
    call_target: Optional[str] = None
    approve_spender: Optional[str] = None
    calldata: Optional[str] = None
    value_wei: int = 0
    disabled_reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.disabled_reason and self.amount_out_raw > 0

    def amt_in(self) -> float:
        return self.amount_in_raw / 10 ** TOKENS[self.token_in]["decimals"]

    def amt_out(self) -> float:
        return self.amount_out_raw / 10 ** TOKENS[self.token_out]["decimals"]


@dataclass
class Candidate:
    family: str                       # 'A', 'AN', 'AR', 'NW', 'NU', or 'B'
    variant: str                      # human-readable variant label
    input_token: str
    size_label: str
    size_usdc: float
    legs: list[LegQuote]
    working_capital_raw: int          # required pre-funded / flash amount (input token)
    flash_token: str
    gross_edge_usdc: float = 0.0
    gas_units: int = 0
    gas_cost_usdc: float = 0.0
    priority_fee_usdc: float = 0.0
    base_fee_gwei: float = 0.0
    eth_price_usdc: float = 0.0
    gas_model_source: str = ""
    bribe_usdc: float = 0.0
    margin_usdc: float = 0.0
    quote_age_ms: float = 0.0
    net_profit_usdc: float = 0.0
    profit_basket_raw: dict = field(default_factory=dict)  # symbol -> raw
    profit_basket_usdc: dict = field(default_factory=dict)  # symbol -> usdc value
    native_leg_present: bool = False
    native_leg_role: str = ""
    native_notional_usdc: float = 0.0
    native_share_bps: float = 0.0
    graph_shape: str = ""
    shape_id: str = ""
    stable_to_dai_shape: str = ""
    dai_to_weth_shape: str = ""
    native_outlet_shape: str = ""
    route_policy: str = ROUTE_POLICY_SHADOW
    aggregator_count: int = 0
    estimated_quote_calls: int = 0
    uses_psm: bool = False
    uses_univ3_buy: bool = False
    uses_aggregator_buy: bool = False
    pruned_by_policy: bool = False
    policy_reason: str = ""
    executable: bool = False          # every leg has calldata
    rejected: bool = False
    reject_reason: str = ""

    def route_summary(self) -> str:
        parts = [self.legs[0].token_in] if self.legs else []
        for leg in self.legs:
            parts.append(f"--{leg.venue}-->{leg.token_out}")
        return "".join(parts)


@dataclass
class StableToDaiPlan:
    """Bounded Family A prefix that turns a stable input into DAI."""

    label: str
    shape: str
    legs: list[LegQuote]
    dai_raw: int
    graph_shape: str

    @property
    def ok(self) -> bool:
        return bool(self.legs) and all(leg.ok for leg in self.legs) and self.dai_raw > 0


@dataclass
class DaiToWethPlan:
    """Bounded Family A middle leg that turns DAI into WETH."""

    label: str
    shape: str
    legs: list[LegQuote]
    weth_raw: int
    graph_shape: str

    @property
    def ok(self) -> bool:
        return bool(self.legs) and all(leg.ok for leg in self.legs) and self.weth_raw > 0


# ─── Valuation ───────────────────────────────────────────────────────────────

class Valuation:
    """
    Unified multi-token valuation. Quote token is USDC.

      * USDC          -> 1:1
      * USDT, DAI     -> ~1:1 with a recorded deviation (stable_deviation_bps)
      * WETH          -> valued at a fresh eth_price_usdc (Native/Uni/Chainlink)

    All values are returned in USDC float terms.
    """

    def __init__(self, eth_price_usdc: float, stable_deviation_bps: dict[str, float] | None = None):
        self.eth_price_usdc = eth_price_usdc
        self.stable_deviation_bps = stable_deviation_bps or {"USDT": 0.0, "DAI": 0.0}

    def value_usdc(self, symbol: str, raw: int) -> float:
        dec = TOKENS[symbol]["decimals"]
        human = raw / 10 ** dec
        if symbol == "USDC":
            return human
        if symbol == "WETH":
            return human * self.eth_price_usdc
        # stable approx 1:1 with recorded deviation
        dev = self.stable_deviation_bps.get(symbol, 0.0)
        return human * (1.0 + dev / 10_000.0)


# ─── Quote adapters ──────────────────────────────────────────────────────────

class QuoteAdapter:
    """Base adapter. Subclasses implement async quote_exact_in()."""

    name = "base"
    enabled = False

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        raise NotImplementedError

    def _disabled(self, token_in: str, token_out: str, amount_in_raw: int, reason: str) -> LegQuote:
        return LegQuote(
            venue=self.name,
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=0,
            source="stub",
            fetched_at=time.time(),
            disabled_reason=reason,
        )


class OfflineModel:
    """
    Deterministic synthetic pricing so the whole pipeline runs with no network.

    Edges are intentionally size-dependent: small sizes are profitable, large
    sizes lose the edge to slippage. This exercises the size grid, the chaining
    logic, multi-token valuation, gas/bribe math, and rejection reasons.
    """

    def __init__(self, eth_price: float = 3000.0):
        self.eth_price = eth_price

    @staticmethod
    def _slip_bps(notional_usdc: float, base: float, k: float) -> float:
        # base + k bps per $100k of notional
        return base + k * (notional_usdc / 100_000.0)

    def stable_to_stable(self, amt_in: float, edge_bps: float, notional: float) -> float:
        slip = self._slip_bps(notional, base=0.2, k=0.5)
        return amt_in * (1.0 + (edge_bps - slip) / 10_000.0)

    def psm_usdc_to_dai(self, amt_in: float) -> float:
        # LitePSM tin commonly 0; model as exact 1:1
        return amt_in

    def buy_weth(self, stable_in: float, discount_bps: float, notional: float) -> float:
        # buy WETH at a discount vs mid (good); slippage grows with notional
        slip = self._slip_bps(notional, base=1.0, k=2.0)
        eff_price = self.eth_price * (1.0 + (slip - discount_bps) / 10_000.0)
        return stable_in / eff_price

    def sell_weth(self, weth_in: float, premium_bps: float, notional: float) -> float:
        # sell WETH at a premium vs mid (good); slippage grows with notional
        slip = self._slip_bps(notional, base=1.0, k=2.0)
        eff_price = self.eth_price * (1.0 + (premium_bps - slip) / 10_000.0)
        return weth_in * eff_price


class OfflineAdapter(QuoteAdapter):
    """Synthetic adapter used in offline shadow mode for a specific venue role."""

    def __init__(self, name: str, model: OfflineModel, role: str, edge_bps: float):
        self.name = name
        self.enabled = True
        self.model = model
        self.role = role          # 'stable', 'psm', 'buy_weth', 'sell_weth'
        self.edge_bps = edge_bps

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        din = TOKENS[token_in]["decimals"]
        dout = TOKENS[token_out]["decimals"]
        amt_in = amount_in_raw / 10 ** din
        notional = amt_in if token_in != "WETH" else amt_in * self.model.eth_price

        if self.role == "psm":
            out = self.model.psm_usdc_to_dai(amt_in)
        elif self.role == "stable":
            out = self.model.stable_to_stable(amt_in, self.edge_bps, notional)
        elif self.role == "buy_weth":
            out = self.model.buy_weth(amt_in, self.edge_bps, notional)
        elif self.role == "sell_weth":
            out = self.model.sell_weth(amt_in, self.edge_bps, notional)
        else:
            return self._disabled(token_in, token_out, amount_in_raw, f"unknown_role:{self.role}")

        return LegQuote(
            venue=self.name,
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=int(out * 10 ** dout),
            fee_bps=0.0,
            source="offline",
            fetched_at=time.time(),
            extra={"role": self.role, "edge_bps": self.edge_bps},
        )


class NativeQuoteAdapter(QuoteAdapter):
    """
    Live Native PMM/CreditVault pricing via the existing read-only RFQ client.

    Uses orderbook VWAP for shadow pricing. Firm-quote calldata is intentionally
    deferred to the executor at submit time (quotes are valid only ~15s), so the
    detector marks the leg priced-but-not-yet-executable.
    """

    name = "Native"

    def __init__(self, quote_symbol: str = "USDT"):
        self.enabled = False
        self.quote_symbol = quote_symbol
        self._client = None

    def activate(self):
        try:
            from feeds.native_rfq import NativeRFQClient  # read-only client
            qmeta = TOKENS[self.quote_symbol]
            self._client = NativeRFQClient(
                quote_address=qmeta["address"],
                quote_symbol=self.quote_symbol,
                quote_decimals=qmeta["decimals"],
            )
            self.enabled = True
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Native adapter could not activate: %s", exc)
            self.enabled = False

    async def refresh(self):
        if self.enabled and self._client is not None:
            await self._client.update_orderbook()

    async def close(self):
        if self._client is not None and hasattr(self._client, "close"):
            await self._client.close()

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        if not self.enabled or self._client is None:
            return self._disabled(token_in, token_out, amount_in_raw, "native_adapter_disabled")
        # Native orderbook here is WETH/<quote>. Support WETH->quote (sell)
        # and quote->WETH (buy). Do not silently treat USDC as USDT.
        try:
            if token_in == "WETH":
                if token_out != self.quote_symbol:
                    return self._disabled(token_in, token_out, amount_in_raw, "native_quote_token_mismatch")
                size_weth = amount_in_raw / 10 ** 18
                res = self._client.get_vwap(size_weth, "bid")  # sell WETH
                if not res:
                    return self._disabled(token_in, token_out, amount_in_raw, "native_no_liquidity")
                out_raw = int(res["total_usdt"] * 10 ** TOKENS[token_out]["decimals"])
                extra = {
                    "calldata_via": "firm-quote@exec",
                    "native_role": "WETH_SELL_OUTLET",
                    "vwap_price": res["vwap"],
                    "total_quote": res["total_usdt"],
                }
            elif token_out == "WETH":
                if token_in != self.quote_symbol:
                    return self._disabled(token_in, token_out, amount_in_raw, "native_quote_token_mismatch")
                # buy WETH with an exact stable budget. Walk USDT/WETH levels by
                # stable amount so output cannot be overstated under slippage.
                book = self._client.orderbook
                if not book:
                    return self._disabled(token_in, token_out, amount_in_raw, "native_no_book")
                stable_in = amount_in_raw / 10 ** TOKENS[token_in]["decimals"]
                buy = self._buy_weth_for_budget(stable_in)
                if buy is None:
                    return self._disabled(token_in, token_out, amount_in_raw, "native_no_liquidity")
                out_raw = int(buy["weth_out"] * 10 ** 18)
                extra = {
                    "calldata_via": "firm-quote@exec",
                    "native_role": "WETH_BUY_SOURCE",
                    **buy,
                }
            else:
                return self._disabled(token_in, token_out, amount_in_raw, "native_pair_unsupported")
        except Exception as exc:
            return self._disabled(token_in, token_out, amount_in_raw, f"native_error:{exc}")

        book = self._client.orderbook
        age_ms = (time.time() - book.timestamp) * 1000.0 if book else 0.0
        extra["orderbook_age_ms"] = age_ms
        return LegQuote(
            venue=self.name,
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=out_raw,
            source="live",
            fetched_at=time.time(),
            disabled_reason="",  # priced; calldata built by executor via firm-quote
            extra=extra,
        )

    def _buy_weth_for_budget(self, stable_budget: float) -> Optional[dict]:
        book = self._client.orderbook if self._client else None
        if not book or not book.usdt_bid_levels or stable_budget <= 0:
            return None
        remaining = stable_budget
        used = 0.0
        weth_out = 0.0
        levels_consumed = 0
        for level in book.usdt_bid_levels:
            if remaining <= 1e-9:
                break
            fill_stable = min(remaining, level.size)
            if fill_stable <= 0 or level.price <= 0:
                continue
            used += fill_stable
            weth_out += fill_stable * level.price
            remaining -= fill_stable
            levels_consumed += 1
        tolerance = max(1e-6, stable_budget * 1e-9)
        if remaining > tolerance or weth_out <= 0:
            return None
        return {
            "used_budget": used,
            "unused_budget": max(0.0, remaining),
            "weth_out": weth_out,
            "vwap_price": used / weth_out,
            "levels_consumed": levels_consumed,
        }


class DisabledAdapter(QuoteAdapter):
    """Placeholder for venues whose calldata cannot yet be safely constructed.

    Used for LI.FI, DexAggregator/Core, Uni V4 until their calldata builders are
    wired and fork-verified. Records a clear reason instead of guessing calldata.
    """

    def __init__(self, name: str, reason: str):
        self.name = name
        self.enabled = False
        self.reason = reason

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        return self._disabled(token_in, token_out, amount_in_raw, self.reason)


class _LiveAggregatorAdapter(QuoteAdapter):
    """Executable aggregator quote adapter for bounded multi-leg templates.

    Uses each provider's exact-in swap endpoint because the executor needs
    target/calldata/value/approvalSpender, not only an indicative price.
    """

    name = "DexAggregator"

    def __init__(
        self,
        providers: list[object],
        slippage_bps: int = 20,
        max_quote_age_ms: float = 2_000.0,
        floor_buffer_bps: int = 0,
        detector_floor_slippage_bps: int | None = None,
    ):
        self.enabled = bool(providers)
        self.providers = providers
        self.slippage_bps = slippage_bps
        self.max_quote_age_ms = max_quote_age_ms
        self.detector_floor_slippage_bps = (
            max(0, int(slippage_bps))
            if detector_floor_slippage_bps is None
            else max(0, int(detector_floor_slippage_bps))
        )
        self.floor_buffer_bps = max(0, int(floor_buffer_bps))

    async def close(self):
        seen: set[int] = set()
        for provider in self.providers:
            if id(provider) in seen:
                continue
            seen.add(id(provider))
            close = getattr(provider, "close", None)
            if close is not None:
                await close()

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        if token_in not in TOKENS or token_out not in TOKENS:
            return self._disabled(token_in, token_out, amount_in_raw, "aggregator_token_unsupported")
        if token_in == token_out:
            return self._disabled(token_in, token_out, amount_in_raw, "aggregator_same_token")
        if amount_in_raw <= 0:
            return self._disabled(token_in, token_out, amount_in_raw, "aggregator_zero_amount")
        if not taker:
            return self._disabled(token_in, token_out, amount_in_raw, "aggregator_taker_required")
        if not self.providers:
            return self._disabled(token_in, token_out, amount_in_raw, "aggregator_no_providers_enabled")

        attempts = []
        best: LegQuote | None = None
        src = TOKENS[token_in]["address"]
        dst = TOKENS[token_out]["address"]
        for provider in self.providers:
            provider_name = getattr(provider, "name", provider.__class__.__name__)
            try:
                swap = await provider.swap_exact_in(
                    src,
                    dst,
                    amount_in_raw,
                    taker,
                    slippage_bps=self.slippage_bps,
                    disable_estimate=True,
                )
                quote = self._leg_from_swap(provider_name, swap, token_in, token_out, amount_in_raw)
                attempts.append(self._attempt_row(provider_name, quote=quote))
                if quote.ok and (best is None or quote.amount_out_raw > best.amount_out_raw):
                    best = quote
            except Exception as exc:
                attempts.append({"provider": provider_name, "error": _short_error(exc)})

        if best is None:
            reason = ";".join(
                f"{x.get('provider')}:{x.get('error') or x.get('disabled_reason') or 'no_quote'}"
                for x in attempts[:4]
            )
            disabled_quote = self._disabled(
                token_in,
                token_out,
                amount_in_raw,
                f"aggregator_no_executable_quote[{reason}]",
            )
            disabled_quote.extra["provider_results"] = attempts
            denied_hits: list[str] = []
            for attempt in attempts:
                denied_hits.extend(attempt.get("denied_dex_route_hits") or [])
            if denied_hits:
                disabled_quote.extra["denied_dex_route_hits"] = sorted(set(denied_hits))
            return disabled_quote
        best.extra["provider_results"] = attempts
        return best

    def _leg_from_swap(
        self,
        provider_name: str,
        swap: object,
        token_in: str,
        token_out: str,
        amount_in_raw: int,
    ) -> LegQuote:
        disabled = getattr(swap, "unsupported_reason", "") or ""
        if disabled.startswith("spender_differs_from_call_target:"):
            # MultiLeg RouteStep supports a separate approval spender; this was
            # unsupported only by the older single-aggregator contract.
            disabled = ""
        calldata = getattr(swap, "calldata", "") or ""
        router = getattr(swap, "router", "") or ""
        spender = getattr(swap, "approval_spender", None) or router
        protocols = getattr(swap, "protocols", None)
        contains_native, hits = _route_contains_native(protocols, calldata)
        contains_denied_dex, denied_hits = _route_contains_denied_dex(protocols)
        if contains_native:
            disabled = f"aggregator_route_contains_native:{'|'.join(hits[:4])}"
        elif contains_denied_dex:
            disabled = f"aggregator_route_contains_denied_dex:{'|'.join(denied_hits[:4])}"
        elif not router:
            disabled = "aggregator_missing_call_target"
        elif not spender:
            disabled = "aggregator_missing_approval_spender"
        elif not calldata or calldata == "0x":
            disabled = "aggregator_empty_calldata"

        quoted_out_raw = int(getattr(swap, "dst_amount_raw", 0) or 0)
        executable_out_raw = quoted_out_raw
        floor_bps = max(0, int(self.detector_floor_slippage_bps) + self.floor_buffer_bps)
        if quoted_out_raw > 0 and floor_bps > 0:
            executable_out_raw = quoted_out_raw * max(0, 10_000 - floor_bps) // 10_000
        return LegQuote(
            venue=self.name,
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=executable_out_raw,
            source="live",
            fetched_at=time.time(),
            call_target=router,
            approve_spender=spender,
            calldata=calldata,
            value_wei=int(getattr(swap, "value", 0) or 0),
            disabled_reason=disabled,
            extra={
                "provider": provider_name,
                "router": router,
                "approval_spender": spender,
                "gas_estimate": getattr(swap, "gas", None),
                "slippage_bps": self.slippage_bps,
                "detector_floor_slippage_bps": self.detector_floor_slippage_bps,
                "floor_buffer_bps": self.floor_buffer_bps,
                "floor_total_bps": floor_bps,
                "rfq_disabled": getattr(swap, "disable_rfq", None),
                "quoted_amount_out_raw": quoted_out_raw,
                "executable_amount_out_raw": executable_out_raw,
                "protocols": protocols,
                "native_route_hits": hits,
                "denied_dex_route_hits": denied_hits,
                "quote_mode": "swap_exact_in",
            },
        )

    @staticmethod
    def _attempt_row(provider_name: str, quote: LegQuote) -> dict:
        row = {
            "provider": provider_name,
            "amount_out_raw": quote.amount_out_raw,
            "quoted_amount_out_raw": quote.extra.get("quoted_amount_out_raw", quote.amount_out_raw),
            "router": quote.call_target,
            "approval_spender": quote.approve_spender,
            "disabled_reason": quote.disabled_reason,
        }
        gas = quote.extra.get("gas_estimate")
        if gas is not None:
            row["gas_estimate"] = gas
        if "rfq_disabled" in quote.extra:
            row["rfq_disabled"] = quote.extra["rfq_disabled"]
        denied_hits = quote.extra.get("denied_dex_route_hits")
        if denied_hits:
            row["denied_dex_route_hits"] = denied_hits
        return row


# ─── Detector ────────────────────────────────────────────────────────────────

@dataclass
class GasModel:
    gas_units: int = 1_500_000          # multi-leg routes are gas heavy (ref tx ~1.5-4.2M)
    base_fee_gwei: float = 5.0
    priority_fee_gwei: float = 0.0      # ref txs paid zero priority fee
    eth_price_usdc: float = 3000.0
    dynamic_from_aggregator: bool = False
    aggregator_gas_multiplier: float = 1.0
    aggregator_gas_overhead: int = 0
    min_dynamic_gas_units: int = 0

    def gas_units_for(self, cand: Candidate | None = None) -> int:
        if not self.dynamic_from_aggregator or cand is None:
            return int(self.gas_units)
        agg_gas = _candidate_aggregator_gas_estimate(cand)
        if agg_gas <= 0:
            return int(self.gas_units)
        dynamic_units = int(agg_gas * max(0.0, self.aggregator_gas_multiplier)) + max(0, int(self.aggregator_gas_overhead))
        if self.min_dynamic_gas_units > 0:
            dynamic_units = max(dynamic_units, int(self.min_dynamic_gas_units))
        return max(1, dynamic_units)

    def gas_cost_usdc(self, cand: Candidate | None = None) -> float:
        eth = self.gas_units_for(cand) * (self.base_fee_gwei + self.priority_fee_gwei) * 1e-9
        return eth * self.eth_price_usdc

    def priority_cost_usdc(self, cand: Candidate | None = None) -> float:
        eth = self.gas_units_for(cand) * self.priority_fee_gwei * 1e-9
        return eth * self.eth_price_usdc

    def source_for(self, cand: Candidate | None = None) -> str:
        if not self.dynamic_from_aggregator:
            return "static"
        agg_gas = _candidate_aggregator_gas_estimate(cand) if cand is not None else 0
        if agg_gas <= 0:
            return "static_fallback_no_aggregator_gas"
        return (
            f"aggregator_gas*{self.aggregator_gas_multiplier:g}"
            f"+{self.aggregator_gas_overhead}"
        )


def _candidate_aggregator_gas_estimate(cand: Candidate) -> int:
    estimates: list[int] = []
    for leg in cand.legs:
        if leg.venue != "DexAggregator":
            continue
        gas = (leg.extra or {}).get("gas_estimate")
        if gas in (None, ""):
            continue
        try:
            estimates.append(int(gas))
        except (TypeError, ValueError):
            continue
    return max(estimates) if estimates else 0


def _latest_base_fee_gwei(rpc_url: str) -> float | None:
    if not rpc_url:
        return None
    try:
        from web3 import Web3
        w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 2.0}))
        block = w3.eth.get_block("latest")
        base_fee = block.get("baseFeePerGas")
        if base_fee is None:
            return None
        return float(int(base_fee)) / WEI_PER_GWEI
    except Exception as exc:
        logger.debug("latest baseFee lookup failed: %s", exc)
        return None


def _native_mid_eth_price_usdc(native: object | None) -> float | None:
    client = getattr(native, "_client", None)
    book = getattr(client, "orderbook", None) if client is not None else None
    if book is None:
        return None
    try:
        sell = float(book.best_sell_price())
        buy = float(book.best_buy_price())
        prices = [p for p in (sell, buy) if p > 0]
        if not prices:
            return None
        return sum(prices) / len(prices)
    except Exception as exc:
        logger.debug("native mid ETH price lookup failed: %s", exc)
        return None


class MultiLegDetector:
    def __init__(
        self,
        adapters: dict[str, QuoteAdapter],
        valuation: Valuation,
        gas_model: GasModel,
        size_grid_usdc: list[float] | None = None,
        taker: str | None = None,
        quote_max_age_ms: float = 2000.0,
        bribe_share: float = 0.5,
        min_net_profit_usdc: float = 0.0,
        min_native_notional_usdc: float = 2_000.0,
        min_native_share_bps: float = 5_000.0,
        family_a_input_tokens: tuple[str, ...] | None = None,
        route_policy: str = ROUTE_POLICY_SHADOW,
        hot_shapes: tuple[str, ...] | None = None,
        max_quote_calls: int = 0,
        max_aggregator_legs: int = -1,
        anchored_margin_usdc: float = 5.0,
    ):
        self.adapters = adapters
        self.val = valuation
        self.gas = gas_model
        self.size_grid = size_grid_usdc or DEFAULT_SIZE_GRID_USDC
        self.taker = taker
        self.quote_max_age_ms = quote_max_age_ms
        self.bribe_share = bribe_share
        self.min_net_profit_usdc = min_net_profit_usdc
        self.min_native_notional_usdc = min_native_notional_usdc
        self.min_native_share_bps = min_native_share_bps
        self.route_policy = (route_policy or ROUTE_POLICY_SHADOW).strip().lower()
        if self.route_policy not in (ROUTE_POLICY_SHADOW, ROUTE_POLICY_HOT):
            self.route_policy = ROUTE_POLICY_SHADOW
        self.hot_shapes = {s.strip() for s in (hot_shapes or ()) if s.strip()}
        self.max_quote_calls = int(max_quote_calls or 0)
        self.max_aggregator_legs = int(max_aggregator_legs)
        self.anchored_margin_usdc = float(anchored_margin_usdc)
        if self.route_policy == ROUTE_POLICY_HOT and not self.hot_shapes:
            # Hot mode without an explicit allowlist defaults to lower-latency
            # shapes rather than the full research set.
            if self.max_aggregator_legs < 0:
                self.max_aggregator_legs = 1
            if self.max_quote_calls <= 0:
                self.max_quote_calls = 3
        cleaned = []
        for token in family_a_input_tokens or ():
            sym = token.strip().upper()
            if sym in ("USDC", "USDT") and sym not in cleaned:
                cleaned.append(sym)
        self.family_a_input_tokens = tuple(cleaned)

    # ── public API ──────────────────────────────────────────────────────────

    async def scan(self, families: tuple[str, ...] = ("A", "B")) -> list[Candidate]:
        candidates: list[Candidate] = []
        for size in self.size_grid:
            if "AN" in families:
                candidates.extend(await self._template_an_candidates(size))
            if "AR" in families:
                candidates.extend(await self._template_ar_candidates(size))
            if "NW" in families:
                candidates.extend(await self._template_nw_candidates(size))
            if "NU" in families:
                candidates.extend(await self._template_nu_candidates(size))
            if "A" in families:
                candidates.extend(await self._template_a_candidates(size))
            if "B" in families:
                candidates.append(await self._template_b(size))
        return candidates

    # ── Template Family AN ────────────────────────────────────────────────────
    # Native-anchored stable-borrow direction:
    #   off-chain lock Native sell N WETH -> M stable
    #   executable route spends at most M - gas - margin stable through an
    #   aggregator to buy >= N WETH, then executes the locked Native calldata.
    async def _template_an_candidates(self, size_weth: float) -> list[Candidate]:
        input_token = "USDT"
        shape_id = f"AN.{input_token}.NATIVE_LOCK_SELL_WETH.AGG_BUY_WETH"
        allowed, reason = self._shape_allowed_exact(shape_id, aggregator_count=1, quote_calls=2)
        if not allowed and self.route_policy == ROUTE_POLICY_HOT:
            return []

        weth_raw = int(size_weth * 10 ** TOKENS["WETH"]["decimals"])
        native_leg = await self._locked_native_leg("WETH", input_token, weth_raw)
        legs: list[LegQuote] = []
        if not native_leg.ok:
            legs.append(native_leg)
            cand = Candidate(
                family="AN",
                variant=f"NativeLocked:{size_weth:g}WETH->NO_LOCK",
                input_token=input_token,
                size_label=f"{size_weth:g} WETH",
                size_usdc=size_weth * self.val.eth_price_usdc,
                legs=legs,
                working_capital_raw=0,
                flash_token=input_token,
                native_leg_present=False,
                native_leg_role="WETH_SELL_OUTLET",
                graph_shape="family-an/native-lock-failed",
                shape_id=shape_id,
                route_policy=self.route_policy,
                pruned_by_policy=not allowed,
                policy_reason=reason,
            )
            return [self._finalize(cand, final_token=input_token, final_raw=0)]

        locked_out_raw = native_leg.amount_out_raw
        if self.bribe_share >= 1.0:
            cand = Candidate(
                family="AN",
                variant=f"NativeLocked:{size_weth:g}WETH->BRIBE_SHARE_TOO_HIGH",
                input_token=input_token,
                size_label=f"{size_weth:g} WETH",
                size_usdc=size_weth * self.val.eth_price_usdc,
                legs=[native_leg],
                working_capital_raw=0,
                flash_token=input_token,
                native_leg_present=True,
                native_leg_role="WETH_SELL_OUTLET",
                graph_shape="family-an/native-locked/bribe-share-too-high",
                shape_id=shape_id,
                route_policy=self.route_policy,
                margin_usdc=self.anchored_margin_usdc,
            )
            cand = self._finalize(cand, final_token=input_token, final_raw=locked_out_raw)
            cand.rejected = True
            cand.reject_reason = "anchored_bribe_share_too_high"
            return [cand]

        required_post_gas_edge_usdc = self.anchored_margin_usdc / max(1e-9, 1.0 - self.bribe_share)
        gas_budget_raw = int(self.gas.gas_cost_usdc() * 10 ** TOKENS[input_token]["decimals"])
        required_post_gas_edge_raw = int(required_post_gas_edge_usdc * 10 ** TOKENS[input_token]["decimals"])
        acquisition_budget_raw = max(0, locked_out_raw - gas_budget_raw - required_post_gas_edge_raw)
        agg = self.adapters.get("weth_buy_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
        if agg and acquisition_budget_raw > 0:
            acquisition_leg = await agg.quote_exact_in(input_token, "WETH", acquisition_budget_raw, self.taker)
        else:
            acquisition_leg = self._disabled_leg(
                "DexAggregator",
                input_token,
                "WETH",
                acquisition_budget_raw,
                "aggregator_not_configured" if agg is None else "anchored_zero_acquisition_budget",
            )

        legs = [acquisition_leg, native_leg]
        cand = Candidate(
            family="AN",
            variant=f"NativeLocked:{size_weth:g}WETH->OKX->{input_token}",
            input_token=input_token,
            size_label=f"{size_weth:g} WETH",
            size_usdc=size_weth * self.val.eth_price_usdc,
            legs=legs,
            working_capital_raw=acquisition_budget_raw,
            flash_token=input_token,
            native_leg_present=True,
            native_leg_role="WETH_SELL_OUTLET",
            graph_shape="family-an/native-locked-sell/agg-acquire-weth/native-exec",
            shape_id=shape_id,
            stable_to_dai_shape="NATIVE_LOCKED",
            dai_to_weth_shape="AGG_WETH",
            native_outlet_shape=f"NATIVE_{input_token}",
            route_policy=self.route_policy,
            pruned_by_policy=not allowed,
            policy_reason=reason,
            margin_usdc=self.anchored_margin_usdc,
        )
        cand = self._finalize(cand, final_token=input_token, final_raw=locked_out_raw)
        if acquisition_leg.ok and acquisition_leg.amount_out_raw < weth_raw:
            cand.rejected = True
            cand.reject_reason = (
                "anchored_acquisition_underfill"
                f"[{acquisition_leg.amount_out_raw}<{weth_raw}]"
            )
        return [cand]

    async def _locked_native_leg(self, token_in: str, token_out: str, amount_in_raw: int) -> LegQuote:
        native = self.adapters.get("native")
        if native is None:
            return self._disabled_leg("Native", token_in, token_out, amount_in_raw, "native_not_configured")
        leg = await native.quote_exact_in(token_in, token_out, amount_in_raw, self.taker)
        if not leg.ok:
            return leg
        client = getattr(native, "_client", None)
        if client is None or not self.taker:
            return leg
        try:
            fq = await client.get_firm_quote(
                token_in=TOKENS[token_in]["address"],
                token_out=TOKENS[token_out]["address"],
                amount_raw=amount_in_raw,
                taker=self.taker,
            )
        except Exception as exc:
            return self._disabled_leg("Native", token_in, token_out, amount_in_raw, f"native_firm_lock_error:{_short_error(exc)}")
        leg.amount_in_raw = int(fq.amount_in_raw)
        leg.amount_out_raw = int(fq.amount_out_raw)
        leg.call_target = fq.router
        leg.approve_spender = fq.router
        leg.calldata = fq.calldata
        leg.value_wei = int(fq.value)
        leg.fetched_at = fq.fetched_at
        leg.extra.update({
            "calldata_via": "firm-quote@detector-locked",
            "firm_quote_locked": True,
            "firm_quote_expiry": fq.expiry,
            "firm_quote_age_ms": 0.0,
            "orderbook_age_ms": 0.0,
            "router": fq.router,
        })
        return leg

    def _shape_allowed_exact(self, shape_id: str, aggregator_count: int, quote_calls: int) -> tuple[bool, str]:
        if self.route_policy == ROUTE_POLICY_HOT and self.hot_shapes and shape_id not in self.hot_shapes:
            return False, "hot_shape_not_selected"
        if self.max_aggregator_legs >= 0 and aggregator_count > self.max_aggregator_legs:
            return False, f"max_aggregator_legs[{aggregator_count}>{self.max_aggregator_legs}]"
        if self.max_quote_calls > 0 and quote_calls > self.max_quote_calls:
            return False, f"max_quote_calls[{quote_calls}>{self.max_quote_calls}]"
        return True, ""

    # ── Template Family AR ────────────────────────────────────────────────────
    # Reverse WETH-borrow direction:
    #   Morpho borrows N WETH
    #   aggregator sells N WETH -> stable
    #   Native buys back at least N WETH using stable budget after gas/margin
    #   stable leftovers are the primary profit token.
    async def _template_ar_candidates(self, size_weth: float) -> list[Candidate]:
        stable_token = "USDT"
        shape_id = f"AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_{stable_token}"
        allowed, reason = self._shape_allowed_exact(shape_id, aggregator_count=1, quote_calls=2)
        if not allowed and self.route_policy == ROUTE_POLICY_HOT:
            return []

        weth_raw = int(size_weth * 10 ** TOKENS["WETH"]["decimals"])
        agg = self.adapters.get("weth_sell_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
        if agg:
            sell_leg = await agg.quote_exact_in("WETH", stable_token, weth_raw, self.taker)
        else:
            sell_leg = self._disabled_leg("DexAggregator", "WETH", stable_token, weth_raw, "aggregator_not_configured")

        native_budget_raw = 0
        if sell_leg.ok:
            if self.bribe_share >= 1.0:
                native_budget_raw = 0
            else:
                required_post_gas_edge_usdc = self.anchored_margin_usdc / max(1e-9, 1.0 - self.bribe_share)
                gas_budget_raw = int(self.gas.gas_cost_usdc() * 10 ** TOKENS[stable_token]["decimals"])
                required_post_gas_edge_raw = int(required_post_gas_edge_usdc * 10 ** TOKENS[stable_token]["decimals"])
                native_budget_raw = max(0, sell_leg.amount_out_raw - gas_budget_raw - required_post_gas_edge_raw)

        if native_budget_raw > 0:
            native_leg = await self._locked_native_leg(stable_token, "WETH", native_budget_raw)
        else:
            native_leg = self._disabled_leg(
                "Native",
                stable_token,
                "WETH",
                native_budget_raw,
                "reverse_zero_native_budget" if self.bribe_share < 1.0 else "reverse_bribe_share_too_high",
            )

        cand = Candidate(
            family="AR",
            variant=f"WETH:{size_weth:g}->OKX->{stable_token}->Native->WETH",
            input_token="WETH",
            size_label=f"{size_weth:g} WETH",
            size_usdc=size_weth * self.val.eth_price_usdc,
            legs=[sell_leg, native_leg],
            working_capital_raw=weth_raw,
            flash_token="WETH",
            native_leg_present=True,
            native_leg_role="WETH_BUY_SOURCE",
            graph_shape="family-ar/weth-borrow/agg-sell-weth/native-buy-weth",
            shape_id=shape_id,
            stable_to_dai_shape="AGG_SELL_WETH",
            dai_to_weth_shape="NATIVE_BUY_WETH",
            native_outlet_shape=f"NATIVE_WETH_{stable_token}",
            route_policy=self.route_policy,
            pruned_by_policy=not allowed,
            policy_reason=reason,
            margin_usdc=self.anchored_margin_usdc,
        )
        cand = self._finalize_reverse_weth_borrow(
            cand,
            repay_weth_raw=weth_raw,
            stable_token=stable_token,
            stable_out_raw=sell_leg.amount_out_raw if sell_leg.ok else 0,
            native_stable_in_raw=native_leg.amount_in_raw if native_leg.ok else native_budget_raw,
            native_weth_out_raw=native_leg.amount_out_raw if native_leg.ok else 0,
        )
        return [cand]

    # ── Template Family NW ────────────────────────────────────────────────────
    # Native-first WETH-borrow direction:
    #   Morpho borrows N WETH
    #   locked Native sells exactly N WETH -> USDC
    #   OKX/DexAggregator spends all USDC -> WETH with slippage/floor protection
    #   final WETH must cover flash repay + profit delta.
    async def _template_nw_candidates(self, size_weth: float) -> list[Candidate]:
        stable_token = "USDC"
        shape_id = "NW.WETH.NATIVE_SELL_WETH.AGG_BUY_WETH_USDC"
        allowed, reason = self._shape_allowed_exact(shape_id, aggregator_count=1, quote_calls=2)
        if not allowed and self.route_policy == ROUTE_POLICY_HOT:
            return []

        weth_raw = int(size_weth * 10 ** TOKENS["WETH"]["decimals"])
        native_leg = await self._locked_native_leg("WETH", stable_token, weth_raw)
        if native_leg.ok:
            agg = self.adapters.get("weth_buy_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
            if agg:
                buyback_leg = await agg.quote_exact_in(stable_token, "WETH", native_leg.amount_out_raw, self.taker)
            else:
                buyback_leg = self._disabled_leg("DexAggregator", stable_token, "WETH", 0, "aggregator_not_configured")
        else:
            buyback_leg = self._disabled_leg("DexAggregator", stable_token, "WETH", 0, "native_leg_unavailable")

        cand = Candidate(
            family="NW",
            variant=f"WETH:{size_weth:g}->Native->{stable_token}->OKX->WETH",
            input_token="WETH",
            size_label=f"{size_weth:g} WETH",
            size_usdc=size_weth * self.val.eth_price_usdc,
            legs=[native_leg, buyback_leg],
            working_capital_raw=weth_raw,
            flash_token="WETH",
            native_leg_present=True,
            native_leg_role="WETH_SELL_OUTLET",
            graph_shape="family-nw/weth-borrow/native-sell-weth/agg-buy-weth",
            shape_id=shape_id,
            stable_to_dai_shape="NATIVE_SELL_WETH",
            dai_to_weth_shape="AGG_BUY_WETH",
            native_outlet_shape=f"NATIVE_{stable_token}",
            route_policy=self.route_policy,
            pruned_by_policy=not allowed,
            policy_reason=reason,
            margin_usdc=self.anchored_margin_usdc,
        )
        cand = self._finalize_native_first(
            cand,
            final_token="WETH",
            final_raw=buyback_leg.amount_out_raw if buyback_leg.ok else 0,
            repay_token="WETH",
            repay_raw=weth_raw,
            underfill_reason="native_first_weth_repay_underfill",
        )
        return [cand]

    # ── Template Family NU ────────────────────────────────────────────────────
    # Native-first USDC-borrow direction:
    #   Morpho borrows N USDC
    #   locked Native buys WETH with exactly N USDC
    #   OKX/DexAggregator sells all WETH -> USDC with slippage/floor protection
    #   final USDC must cover flash repay + profit delta.
    async def _template_nu_candidates(self, size_usdc: float) -> list[Candidate]:
        stable_token = "USDC"
        shape_id = "NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC"
        allowed, reason = self._shape_allowed_exact(shape_id, aggregator_count=1, quote_calls=2)
        if not allowed and self.route_policy == ROUTE_POLICY_HOT:
            return []

        stable_raw = int(size_usdc * 10 ** TOKENS[stable_token]["decimals"])
        native_leg = await self._locked_native_leg(stable_token, "WETH", stable_raw)
        if native_leg.ok:
            agg = self.adapters.get("weth_sell_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
            if agg:
                sell_leg = await agg.quote_exact_in("WETH", stable_token, native_leg.amount_out_raw, self.taker)
            else:
                sell_leg = self._disabled_leg("DexAggregator", "WETH", stable_token, 0, "aggregator_not_configured")
        else:
            sell_leg = self._disabled_leg("DexAggregator", "WETH", stable_token, 0, "native_leg_unavailable")

        cand = Candidate(
            family="NU",
            variant=f"{stable_token}:{size_usdc:g}->Native->WETH->OKX->{stable_token}",
            input_token=stable_token,
            size_label=f"{size_usdc:g} {stable_token}",
            size_usdc=size_usdc,
            legs=[native_leg, sell_leg],
            working_capital_raw=stable_raw,
            flash_token=stable_token,
            native_leg_present=True,
            native_leg_role="WETH_BUY_SOURCE",
            graph_shape="family-nu/usdc-borrow/native-buy-weth/agg-sell-weth",
            shape_id=shape_id,
            stable_to_dai_shape="NATIVE_BUY_WETH",
            dai_to_weth_shape="AGG_SELL_WETH",
            native_outlet_shape="NATIVE_WETH_SOURCE",
            route_policy=self.route_policy,
            pruned_by_policy=not allowed,
            policy_reason=reason,
            margin_usdc=self.anchored_margin_usdc,
        )
        cand = self._finalize_native_first(
            cand,
            final_token=stable_token,
            final_raw=sell_leg.amount_out_raw if sell_leg.ok else 0,
            repay_token=stable_token,
            repay_raw=stable_raw,
            underfill_reason="native_first_usdc_repay_underfill",
        )
        return [cand]

    # ── Template Family A ─────────────────────────────────────────────────────
    # stable in -> bounded stable-to-WETH plan -> Native WETH outlet.
    # DAI/PSM remains a research path, but hot mode can select the direct
    # aggregator WETH path to minimize quote latency.
    async def _template_a(self, size_usdc: float) -> Candidate:
        """Compatibility helper: return the best Family A candidate for a size."""
        candidates = await self._template_a_candidates(size_usdc)
        if not candidates:
            return Candidate(
                family="A",
                variant="A:no-candidate",
                input_token="USDC",
                size_label=f"{size_usdc:,.0f}",
                size_usdc=size_usdc,
                legs=[],
                working_capital_raw=0,
                flash_token="USDC",
                native_leg_role="WETH_SELL_OUTLET",
                graph_shape="family-a/no-candidate",
                rejected=True,
                reject_reason="no_family_a_candidates",
            )
        return sorted(candidates, key=lambda c: (c.rejected, -c.net_profit_usdc))[0]

    async def _template_a_candidates(self, size_usdc: float) -> list[Candidate]:
        candidates: list[Candidate] = []
        for input_token in self._family_a_input_tokens():
            size_raw = int(size_usdc * 10 ** TOKENS[input_token]["decimals"])
            direct = await self._template_a_direct_weth_candidate(input_token, size_usdc, size_raw)
            if direct is not None:
                candidates.append(direct)
            plans = await self._stable_to_dai_plans(input_token, size_raw)
            for plan in plans:
                candidates.extend(await self._template_a_from_plans(
                    input_token=input_token,
                    size_usdc=size_usdc,
                    size_raw=size_raw,
                    stable_plan=plan,
                ))
        return candidates

    def _family_a_input_tokens(self) -> tuple[str, ...]:
        if self.family_a_input_tokens:
            return self.family_a_input_tokens
        native = self.adapters.get("native")
        quote_symbol = getattr(native, "quote_symbol", "") if native else ""
        if quote_symbol in ("USDC", "USDT"):
            return (quote_symbol,)
        return ("USDC",)

    async def _template_a_direct_weth_candidate(
        self,
        input_token: str,
        size_usdc: float,
        size_raw: int,
    ) -> Candidate | None:
        """Direct hot path: stable -> DexAggregator -> WETH -> Native -> stable.

        This lets the aggregator solve the local stable-to-WETH path internally
        (including PSM/DAI if it is best) while the detector keeps Native as the
        explicit final outlet.
        """
        allowed, reason = self._shape_allowed_by_policy(input_token, "SKIP_DAI", "AGG_WETH")
        if not allowed:
            if self.route_policy == ROUTE_POLICY_HOT:
                return None

        agg = self.adapters.get("weth_buy_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
        if agg:
            leg_buy = await agg.quote_exact_in(input_token, "WETH", size_raw, self.taker)
        else:
            leg_buy = self._disabled_leg("DexAggregator", input_token, "WETH", size_raw, "aggregator_not_configured")

        legs = [leg_buy]
        leg_native = None
        native = self.adapters.get("native")
        if leg_buy.ok:
            if native:
                leg_native = await native.quote_exact_in("WETH", input_token, leg_buy.amount_out_raw, self.taker)
            else:
                leg_native = self._disabled_leg("Native", "WETH", input_token, leg_buy.amount_out_raw, "native_not_configured")
            legs.append(leg_native)

        cand = Candidate(
            family="A",
            variant=f"{input_token}->DexAggregator->WETH->Native->{input_token}",
            input_token=input_token,
            size_label=f"{size_usdc:,.0f}",
            size_usdc=size_usdc,
            legs=legs,
            working_capital_raw=size_raw,
            flash_token=input_token,
            native_leg_present=bool(leg_native and leg_native.venue == "Native"),
            native_leg_role="WETH_SELL_OUTLET",
            graph_shape="family-a/stable-to-weth/agg-weth/native-final-outlet",
        )
        self._annotate_family_a_shape(cand, input_token, "SKIP_DAI", "AGG_WETH")
        if not allowed:
            cand.pruned_by_policy = True
            cand.policy_reason = reason
        return self._finalize(
            cand,
            final_token=input_token,
            final_raw=(leg_native.amount_out_raw if (leg_native and leg_native.ok) else 0),
        )

    async def _stable_to_dai_plans(self, input_token: str, amount_raw: int) -> list[StableToDaiPlan]:
        """Generate strict Family A stable->DAI prefixes.

        Direct aggregator-to-DAI and explicit LitePSM paths are peers. The
        detector ranks them later by executable min-out and full-route economics.
        """
        plans: list[StableToDaiPlan] = []
        psm = self.adapters.get("psm")
        agg = self.adapters.get("stable_agg") or self.adapters.get("dexagg")

        if input_token == "USDC" and self._stable_shape_may_pass_policy(input_token, "USDC_PSM_DAI"):
            if psm:
                leg_psm = await psm.quote_exact_in("USDC", "DAI", amount_raw, self.taker)
            else:
                leg_psm = self._disabled_leg("LitePSM", "USDC", "DAI", amount_raw, "psm_not_configured")
            plans.append(StableToDaiPlan(
                label="LitePSM->DAI",
                shape="USDC_PSM_DAI",
                legs=[leg_psm],
                dai_raw=leg_psm.amount_out_raw if leg_psm.ok else 0,
                graph_shape="family-a/stable-to-dai/usdc-psm-dai",
            ))

        if input_token != "USDC" and self._stable_shape_may_pass_policy(input_token, "AGG_USDC_PSM_DAI"):
            if agg:
                leg_stable = await agg.quote_exact_in(input_token, "USDC", amount_raw, self.taker)
            else:
                leg_stable = self._disabled_leg("DexAggregator", input_token, "USDC", amount_raw, "aggregator_not_configured")
            legs = [leg_stable]
            dai_raw = 0
            if leg_stable.ok:
                if psm:
                    leg_psm = await psm.quote_exact_in("USDC", "DAI", leg_stable.amount_out_raw, self.taker)
                else:
                    leg_psm = self._disabled_leg("LitePSM", "USDC", "DAI", leg_stable.amount_out_raw, "psm_not_configured")
                legs.append(leg_psm)
                dai_raw = leg_psm.amount_out_raw if leg_psm.ok else 0
            plans.append(StableToDaiPlan(
                label="DexAggregator->USDC->LitePSM->DAI",
                shape="AGG_USDC_PSM_DAI",
                legs=legs,
                dai_raw=dai_raw,
                graph_shape="family-a/stable-to-dai/agg-usdc-psm-dai",
            ))

        if self._stable_shape_may_pass_policy(input_token, "AGG_DAI"):
            if agg:
                leg_direct = await agg.quote_exact_in(input_token, "DAI", amount_raw, self.taker)
            else:
                leg_direct = self._disabled_leg("DexAggregator", input_token, "DAI", amount_raw, "aggregator_not_configured")
            plans.append(StableToDaiPlan(
                label="DexAggregator->DAI",
                shape="AGG_DAI",
                legs=[leg_direct],
                dai_raw=leg_direct.amount_out_raw if leg_direct.ok else 0,
                graph_shape="family-a/stable-to-dai/agg-dai",
            ))
        return plans

    async def _dai_to_weth_plans(self, input_token: str, stable_shape: str, dai_raw: int) -> list[DaiToWethPlan]:
        """Generate strict Family A DAI->WETH candidates.

        UniV3 is the deterministic pool-family path; DexAggregator is a peer
        candidate with the existing guard that rejects any route containing
        Native, because Native must remain the final explicit outlet leg.
        """
        plans: list[DaiToWethPlan] = []

        if self._shape_allowed_by_policy(input_token, stable_shape, "UNIV3_WETH")[0]:
            uni_buy = self.adapters.get("univ3_buy")
            if uni_buy:
                leg_uni = await uni_buy.quote_exact_in("DAI", "WETH", dai_raw, self.taker)
            else:
                leg_uni = self._disabled_leg("UniV3", "DAI", "WETH", dai_raw, "univ3_buy_not_configured")
            plans.append(DaiToWethPlan(
                label="UniV3->WETH",
                shape="UNIV3_WETH",
                legs=[leg_uni],
                weth_raw=leg_uni.amount_out_raw if leg_uni.ok else 0,
                graph_shape="family-a/dai-to-weth/univ3",
            ))

        if self._shape_allowed_by_policy(input_token, stable_shape, "AGG_WETH")[0]:
            agg_buy = self.adapters.get("weth_buy_agg") or self.adapters.get("dexagg") or self.adapters.get("stable_agg")
            if agg_buy:
                leg_agg = await agg_buy.quote_exact_in("DAI", "WETH", dai_raw, self.taker)
            else:
                leg_agg = self._disabled_leg("DexAggregator", "DAI", "WETH", dai_raw, "aggregator_not_configured")
            plans.append(DaiToWethPlan(
                label="DexAggregator->WETH",
                shape="AGG_WETH",
                legs=[leg_agg],
                weth_raw=leg_agg.amount_out_raw if leg_agg.ok else 0,
                graph_shape="family-a/dai-to-weth/agg-weth",
            ))

        return plans

    async def _template_a_from_plans(
        self,
        input_token: str,
        size_usdc: float,
        size_raw: int,
        stable_plan: StableToDaiPlan,
    ) -> list[Candidate]:
        if not stable_plan.ok:
            cand = Candidate(
                family="A",
                variant=f"{input_token}->{stable_plan.label}->NO_DAI->Native->{input_token}",
                input_token=input_token,
                size_label=f"{size_usdc:,.0f}",
                size_usdc=size_usdc,
                legs=list(stable_plan.legs),
                working_capital_raw=size_raw,
                flash_token=input_token,
                native_leg_role="WETH_SELL_OUTLET",
                graph_shape=f"{stable_plan.graph_shape}/stable-to-dai-unavailable",
            )
            cand.shape_id = f"A.{input_token}.{stable_plan.shape}.NO_WETH.NATIVE_{input_token}"
            cand.stable_to_dai_shape = stable_plan.shape
            cand.dai_to_weth_shape = "NO_WETH"
            cand.native_outlet_shape = f"NATIVE_{input_token}"
            cand.route_policy = self.route_policy
            return [self._finalize(cand, final_token=input_token, final_raw=0)]

        out: list[Candidate] = []
        for buy_plan in await self._dai_to_weth_plans(input_token, stable_plan.shape, stable_plan.dai_raw):
            legs = list(stable_plan.legs) + list(buy_plan.legs)
            leg_native = None
            native = self.adapters.get("native")
            if buy_plan.ok:
                if native:
                    leg_native = await native.quote_exact_in("WETH", input_token, buy_plan.weth_raw, self.taker)
                else:
                    leg_native = self._disabled_leg("Native", "WETH", input_token, buy_plan.weth_raw, "native_not_configured")
                legs.append(leg_native)

            cand = Candidate(
                family="A",
                variant=f"{input_token}->{stable_plan.label}->{buy_plan.label}->Native->{input_token}",
                input_token=input_token,
                size_label=f"{size_usdc:,.0f}",
                size_usdc=size_usdc,
                legs=legs,
                working_capital_raw=size_raw,
                flash_token=input_token,
                native_leg_present=bool(leg_native and leg_native.venue == "Native"),
                native_leg_role="WETH_SELL_OUTLET",
                graph_shape=f"{stable_plan.graph_shape}/{buy_plan.graph_shape}/native-final-outlet",
            )
            self._annotate_family_a_shape(cand, input_token, stable_plan.shape, buy_plan.shape)
            out.append(self._finalize(
                cand,
                final_token=input_token,
                final_raw=(leg_native.amount_out_raw if (leg_native and leg_native.ok) else 0),
            ))
        return out

    def _stable_shape_may_pass_policy(self, input_token: str, stable_shape: str) -> bool:
        return any(
            self._shape_allowed_by_policy(input_token, stable_shape, buy_shape)[0]
            for buy_shape in FAMILY_A_BUY_SHAPES
        )

    def _shape_allowed_by_policy(self, input_token: str, stable_shape: str, buy_shape: str) -> tuple[bool, str]:
        shape_id = self._family_a_shape_id(input_token, stable_shape, buy_shape)
        aggregator_count, quote_calls = self._family_a_shape_cost(stable_shape, buy_shape)
        if self.route_policy == ROUTE_POLICY_HOT and self.hot_shapes and shape_id not in self.hot_shapes:
            return False, "hot_shape_not_selected"
        if self.max_aggregator_legs >= 0 and aggregator_count > self.max_aggregator_legs:
            return False, f"max_aggregator_legs[{aggregator_count}>{self.max_aggregator_legs}]"
        if self.max_quote_calls > 0 and quote_calls > self.max_quote_calls:
            return False, f"max_quote_calls[{quote_calls}>{self.max_quote_calls}]"
        return True, ""

    @staticmethod
    def _family_a_shape_id(input_token: str, stable_shape: str, buy_shape: str) -> str:
        if stable_shape == "SKIP_DAI" and buy_shape == "AGG_WETH":
            return f"A.{input_token}.AGG_WETH.NATIVE_{input_token}"
        return f"A.{input_token}.{stable_shape}.{buy_shape}.NATIVE_{input_token}"

    @staticmethod
    def _family_a_shape_cost(stable_shape: str, buy_shape: str) -> tuple[int, int]:
        aggregator_count = 0
        if stable_shape == "SKIP_DAI" and buy_shape == "AGG_WETH":
            return 1, 2
        if stable_shape in ("AGG_USDC_PSM_DAI", "AGG_DAI"):
            aggregator_count += 1
        if buy_shape == "AGG_WETH":
            aggregator_count += 1
        univ3_quote_calls = 1 if buy_shape == "UNIV3_WETH" else 0
        native_quote_calls = 1
        return aggregator_count, aggregator_count + univ3_quote_calls + native_quote_calls

    def _annotate_family_a_shape(
        self,
        cand: Candidate,
        input_token: str,
        stable_shape: str,
        buy_shape: str,
    ) -> None:
        cand.shape_id = self._family_a_shape_id(input_token, stable_shape, buy_shape)
        cand.stable_to_dai_shape = stable_shape
        cand.dai_to_weth_shape = buy_shape
        cand.native_outlet_shape = f"NATIVE_{input_token}"
        cand.route_policy = self.route_policy
        allowed, reason = self._shape_allowed_by_policy(input_token, stable_shape, buy_shape)
        if not allowed:
            cand.pruned_by_policy = True
            cand.policy_reason = reason

    @staticmethod
    def _disabled_leg(venue: str, token_in: str, token_out: str, amount_in_raw: int, reason: str) -> LegQuote:
        return LegQuote(
            venue=venue,
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=0,
            source="stub",
            fetched_at=time.time(),
            disabled_reason=reason,
        )

    # ── Template Family B ─────────────────────────────────────────────────────
    # stable in -> Native buys WETH -> Uni sells WETH -> stable out
    async def _template_b(self, size_usdc: float) -> Candidate:
        native = self.adapters.get("native")
        input_token = getattr(native, "quote_symbol", "USDC") if native else "USDC"
        size_raw = int(size_usdc * 10 ** TOKENS[input_token]["decimals"])
        legs: list[LegQuote] = []

        leg_buy = await native.quote_exact_in(input_token, "WETH", size_raw, self.taker) if native else None

        uni_sell = self.adapters.get("univ3_sell")
        leg_sell = None
        if leg_buy and leg_buy.ok and uni_sell:
            leg_sell = await uni_sell.quote_exact_in("WETH", input_token, leg_buy.amount_out_raw, self.taker)

        for lg in (leg_buy, leg_sell):
            if lg is not None:
                legs.append(lg)

        cand = Candidate(
            family="B",
            variant=f"{input_token}->Native->WETH->UniV3->{input_token}",
            input_token=input_token,
            size_label=f"{size_usdc:,.0f}",
            size_usdc=size_usdc,
            legs=legs,
            working_capital_raw=size_raw,
            flash_token=input_token,
            native_leg_present=bool(leg_buy and leg_buy.venue == "Native"),
            native_leg_role="WETH_BUY_SOURCE",
            graph_shape="seed:B/native-weth-source",
        )
        cand.shape_id = f"B.{input_token}.NATIVE_WETH.UNIV3_{input_token}"
        cand.native_outlet_shape = f"UNIV3_{input_token}"
        cand.route_policy = self.route_policy
        return self._finalize(cand, final_token=input_token, final_raw=(leg_sell.amount_out_raw if (leg_sell and leg_sell.ok) else 0))

    # ── shared finalize: economics, freshness, profit basket, rejection ───────
    def _finalize(self, cand: Candidate, final_token: str, final_raw: int) -> Candidate:
        self._refresh_route_diagnostics(cand)
        # Reject if any leg failed or was disabled.
        bad = [lg for lg in cand.legs if not lg.ok]
        if not cand.legs or bad:
            cand.rejected = True
            reasons = ", ".join(f"{lg.venue}:{lg.disabled_reason or 'no_out'}" for lg in bad) or "no_legs"
            cand.reject_reason = f"leg_unavailable[{reasons}]"
            return cand

        # Guardrail: Native must be a present major leg.
        self._annotate_native_constraint(cand)
        if not cand.native_leg_present:
            cand.rejected = True
            cand.reject_reason = "native_leg_missing"
            return cand
        if cand.native_notional_usdc < self.min_native_notional_usdc:
            cand.rejected = True
            cand.reject_reason = (
                f"native_notional_too_small[{cand.native_notional_usdc:.2f}<"
                f"{self.min_native_notional_usdc:.2f}]"
            )
            return cand
        if cand.native_share_bps < self.min_native_share_bps:
            cand.rejected = True
            cand.reject_reason = (
                f"native_share_too_small[{cand.native_share_bps:.0f}bps<"
                f"{self.min_native_share_bps:.0f}bps]"
            )
            return cand

        # Gross edge in USDC value terms (final out value - working capital in value).
        in_value = self.val.value_usdc(cand.input_token, cand.working_capital_raw)
        out_value = self.val.value_usdc(final_token, final_raw)
        cand.gross_edge_usdc = out_value - in_value
        cand.profit_basket_raw = {final_token: final_raw - cand.working_capital_raw if final_token == cand.input_token else final_raw}
        cand.profit_basket_usdc = {final_token: cand.gross_edge_usdc}

        # Economics.
        cand.gas_units = self.gas.gas_units_for(cand)
        cand.gas_cost_usdc = self.gas.gas_cost_usdc(cand)
        cand.priority_fee_usdc = self.gas.priority_cost_usdc(cand)
        cand.base_fee_gwei = self.gas.base_fee_gwei
        cand.eth_price_usdc = self.gas.eth_price_usdc
        cand.gas_model_source = self.gas.source_for(cand)
        net_before_bribe = cand.gross_edge_usdc - cand.gas_cost_usdc
        # Direct builder payment: share of post-gas edge (ref txs used direct builder pay).
        cand.bribe_usdc = max(0.0, net_before_bribe) * self.bribe_share
        cand.net_profit_usdc = net_before_bribe - cand.bribe_usdc

        # Quote freshness (max leg age).
        now = time.time()
        ages = []
        for lg in cand.legs:
            if lg.source == "live":
                ob_age = lg.extra.get("orderbook_age_ms")
                ages.append(ob_age if ob_age is not None else (now - lg.fetched_at) * 1000.0)
        cand.quote_age_ms = max(ages) if ages else 0.0

        cand.executable = all(
            (lg.calldata is not None)
            or (lg.venue in EXECUTOR_BUILDER_VENUES)
            or (lg.call_target is not None and lg.approve_spender is not None)
            for lg in cand.legs
        )

        # Rejection gates.
        if cand.quote_age_ms > self.quote_max_age_ms:
            cand.rejected = True
            cand.reject_reason = f"quote_stale[{cand.quote_age_ms:.0f}ms>{self.quote_max_age_ms:.0f}ms]"
        elif cand.net_profit_usdc <= self.min_net_profit_usdc:
            cand.rejected = True
            cand.reject_reason = f"unprofitable[net={cand.net_profit_usdc:.2f}<= {self.min_net_profit_usdc:.2f}]"
        elif cand.pruned_by_policy:
            cand.rejected = True
            cand.reject_reason = f"pruned_by_policy[{cand.policy_reason}]"
        return cand

    def _finalize_reverse_weth_borrow(
        self,
        cand: Candidate,
        *,
        repay_weth_raw: int,
        stable_token: str,
        stable_out_raw: int,
        native_stable_in_raw: int,
        native_weth_out_raw: int,
    ) -> Candidate:
        self._refresh_route_diagnostics(cand)
        bad = [lg for lg in cand.legs if not lg.ok]
        if not cand.legs or bad:
            cand.rejected = True
            reasons = ", ".join(f"{lg.venue}:{lg.disabled_reason or 'no_out'}" for lg in bad) or "no_legs"
            cand.reject_reason = f"leg_unavailable[{reasons}]"
            return cand

        self._annotate_native_constraint(cand)
        if not cand.native_leg_present:
            cand.rejected = True
            cand.reject_reason = "native_leg_missing"
            return cand
        if cand.native_notional_usdc < self.min_native_notional_usdc:
            cand.rejected = True
            cand.reject_reason = (
                f"native_notional_too_small[{cand.native_notional_usdc:.2f}<"
                f"{self.min_native_notional_usdc:.2f}]"
            )
            return cand
        if cand.native_share_bps < self.min_native_share_bps:
            cand.rejected = True
            cand.reject_reason = (
                f"native_share_too_small[{cand.native_share_bps:.0f}bps<"
                f"{self.min_native_share_bps:.0f}bps]"
            )
            return cand

        stable_left_raw = max(0, stable_out_raw - native_stable_in_raw)
        weth_surplus_raw = max(0, native_weth_out_raw - repay_weth_raw)
        stable_left_usdc = self.val.value_usdc(stable_token, stable_left_raw)
        weth_surplus_usdc = self.val.value_usdc("WETH", weth_surplus_raw)
        cand.gross_edge_usdc = stable_left_usdc + weth_surplus_usdc
        cand.profit_basket_raw = {}
        cand.profit_basket_usdc = {}
        if stable_left_raw > 0:
            cand.profit_basket_raw[stable_token] = stable_left_raw
            cand.profit_basket_usdc[stable_token] = stable_left_usdc
        if weth_surplus_raw > 0:
            cand.profit_basket_raw["WETH"] = weth_surplus_raw
            cand.profit_basket_usdc["WETH"] = weth_surplus_usdc

        cand.gas_units = self.gas.gas_units_for(cand)
        cand.gas_cost_usdc = self.gas.gas_cost_usdc(cand)
        cand.priority_fee_usdc = self.gas.priority_cost_usdc(cand)
        cand.base_fee_gwei = self.gas.base_fee_gwei
        cand.eth_price_usdc = self.gas.eth_price_usdc
        cand.gas_model_source = self.gas.source_for(cand)
        net_before_bribe = cand.gross_edge_usdc - cand.gas_cost_usdc
        cand.bribe_usdc = max(0.0, net_before_bribe) * self.bribe_share
        cand.net_profit_usdc = net_before_bribe - cand.bribe_usdc

        now = time.time()
        ages = []
        for lg in cand.legs:
            if lg.source == "live":
                ob_age = lg.extra.get("orderbook_age_ms")
                ages.append(ob_age if ob_age is not None else (now - lg.fetched_at) * 1000.0)
        cand.quote_age_ms = max(ages) if ages else 0.0

        cand.executable = all(
            (lg.calldata is not None)
            or (lg.venue in EXECUTOR_BUILDER_VENUES)
            or (lg.call_target is not None and lg.approve_spender is not None)
            for lg in cand.legs
        )

        if native_weth_out_raw < repay_weth_raw:
            cand.rejected = True
            cand.reject_reason = f"reverse_native_repay_underfill[{native_weth_out_raw}<{repay_weth_raw}]"
        elif cand.quote_age_ms > self.quote_max_age_ms:
            cand.rejected = True
            cand.reject_reason = f"quote_stale[{cand.quote_age_ms:.0f}ms>{self.quote_max_age_ms:.0f}ms]"
        elif cand.net_profit_usdc <= self.min_net_profit_usdc:
            cand.rejected = True
            cand.reject_reason = f"unprofitable[net={cand.net_profit_usdc:.2f}<= {self.min_net_profit_usdc:.2f}]"
        elif cand.pruned_by_policy:
            cand.rejected = True
            cand.reject_reason = f"pruned_by_policy[{cand.policy_reason}]"
        return cand

    def _finalize_native_first(
        self,
        cand: Candidate,
        *,
        final_token: str,
        final_raw: int,
        repay_token: str,
        repay_raw: int,
        underfill_reason: str,
    ) -> Candidate:
        cand = self._finalize(cand, final_token=final_token, final_raw=final_raw)
        if final_token == repay_token and final_raw < repay_raw:
            cand.rejected = True
            cand.reject_reason = f"{underfill_reason}[{final_raw}<{repay_raw}]"
            return cand
        if cand.rejected:
            return cand
        elif cand.net_profit_usdc <= max(self.min_net_profit_usdc, cand.margin_usdc):
            cand.rejected = True
            cand.reject_reason = (
                f"below_margin[net={cand.net_profit_usdc:.2f}<="
                f"{max(self.min_net_profit_usdc, cand.margin_usdc):.2f}]"
            )
        return cand

    @staticmethod
    def _refresh_route_diagnostics(cand: Candidate) -> None:
        cand.route_policy = cand.route_policy or ROUTE_POLICY_SHADOW
        cand.aggregator_count = sum(1 for lg in cand.legs if lg.venue == "DexAggregator")
        cand.uses_psm = any(lg.venue == "LitePSM" for lg in cand.legs)
        cand.uses_univ3_buy = any(lg.venue == "UniV3" and lg.token_in == "DAI" and lg.token_out == "WETH" for lg in cand.legs)
        cand.uses_aggregator_buy = any(lg.venue == "DexAggregator" and lg.token_out == "WETH" for lg in cand.legs)
        cand.estimated_quote_calls = sum(
            1
            for lg in cand.legs
            if lg.venue in {"DexAggregator", "UniV3", "Native"}
        )

    def _annotate_native_constraint(self, cand: Candidate) -> None:
        native_legs = [lg for lg in cand.legs if lg.ok and lg.venue == "Native"]
        cand.native_leg_present = bool(native_legs)
        if not native_legs:
            cand.native_notional_usdc = 0.0
            cand.native_share_bps = 0.0
            return
        notional = 0.0
        roles = []
        for lg in native_legs:
            in_value = self.val.value_usdc(lg.token_in, lg.amount_in_raw)
            out_value = self.val.value_usdc(lg.token_out, lg.amount_out_raw)
            notional += max(in_value, out_value)
            role = lg.extra.get("native_role")
            if role:
                roles.append(role)
        cand.native_notional_usdc = notional
        cand.native_share_bps = notional / max(cand.size_usdc, 1e-9) * 10_000.0
        if roles:
            cand.native_leg_role = "+".join(sorted(set(roles)))


# ─── Adapter wiring ──────────────────────────────────────────────────────────

def build_adapters(args, model: OfflineModel) -> dict[str, QuoteAdapter]:
    """
    Build the adapter set. In offline mode all roles are synthetic. In live mode
    only explicitly enabled adapters are active; everything else is reported as
    a disabled stub with a clear reason (never unsafe guessed calldata).
    """
    adapters: dict[str, QuoteAdapter] = {}

    if args.offline:
        adapters["stable_agg"] = OfflineAdapter("DexAggregator", model, role="stable", edge_bps=1.5)
        adapters["weth_buy_agg"] = OfflineAdapter("DexAggregator", model, role="buy_weth", edge_bps=args.buy_edge_bps)
        adapters["weth_sell_agg"] = OfflineAdapter("DexAggregator", model, role="sell_weth", edge_bps=args.sell_edge_bps)
        adapters["dexagg"] = adapters["stable_agg"]
        adapters["psm"] = OfflineAdapter("LitePSM", model, role="psm", edge_bps=0.0)
        adapters["univ3_buy"] = OfflineAdapter("UniV3", model, role="buy_weth", edge_bps=args.buy_edge_bps)
        adapters["univ3_sell"] = OfflineAdapter("UniV3", model, role="sell_weth", edge_bps=args.sell_edge_bps)
        adapters["native"] = OfflineAdapter("Native", model, role="sell_weth", edge_bps=args.native_edge_bps)
        # For Template B Native must BUY weth: a buy-role offline native adapter.
        adapters["native_buy"] = OfflineAdapter("Native", model, role="buy_weth", edge_bps=args.native_edge_bps)
        # In offline B path, _template_b calls adapters['native'] for USDC->WETH;
        # route by token in the offline adapter handles both via role, so we wrap:
        adapters["native"] = _OfflineNativeRouter(model, args.native_edge_bps)
        return adapters

    # Live mode: Native priced from read-only RFQ client if enabled.
    native = NativeQuoteAdapter(quote_symbol=args.native_quote_symbol)
    if args.enable_native:
        native.activate()
    adapters["native"] = native if native.enabled else DisabledAdapter("Native", "native_not_enabled(--enable-native)")

    # PSM: deterministic conversion is safe to model; calldata built by executor.
    adapters["psm"] = (
        _LivePsmAdapter(rpc_url=args.rpc) if args.enable_psm else DisabledAdapter("LitePSM", "psm_not_enabled(--enable-psm)")
    )

    # Uniswap V3 quoter via RPC if enabled.
    univ3_fees = _parse_fee_tiers(args.univ3_fees)
    if args.enable_univ3:
        adapters["univ3_buy"] = _LiveUniV3Adapter(side="buy", rpc_url=args.rpc, fee_tiers=univ3_fees)
        adapters["univ3_sell"] = _LiveUniV3Adapter(side="sell", rpc_url=args.rpc, fee_tiers=univ3_fees)
    else:
        adapters["univ3_buy"] = DisabledAdapter("UniV3", "univ3_not_enabled(--enable-univ3)")
        adapters["univ3_sell"] = DisabledAdapter("UniV3", "univ3_not_enabled(--enable-univ3)")

    # Aggregator: exact executable quote only; no guessed calldata.
    if args.enable_aggregator:
        agg_providers = _build_aggregator_providers(args.agg_providers)
        agg = _LiveAggregatorAdapter(
            agg_providers,
            slippage_bps=args.agg_slippage_bps,
            detector_floor_slippage_bps=args.agg_detector_floor_slippage_bps,
            floor_buffer_bps=args.agg_floor_buffer_bps,
        )
        adapters["stable_agg"] = agg if agg.enabled else DisabledAdapter("DexAggregator", "aggregator_no_providers_enabled")
        adapters["weth_buy_agg"] = adapters["stable_agg"]
        adapters["weth_sell_agg"] = adapters["stable_agg"]
        adapters["dexagg"] = adapters["stable_agg"]
    else:
        adapters["stable_agg"] = DisabledAdapter("DexAggregator", "aggregator_not_enabled(--enable-aggregator)")
        adapters["weth_sell_agg"] = adapters["stable_agg"]
        adapters["weth_buy_agg"] = DisabledAdapter("DexAggregator", "aggregator_not_enabled(--enable-aggregator)")
        adapters["dexagg"] = DisabledAdapter("DexAggregator", "aggregator_not_enabled(--enable-aggregator)")

    # Venues deferred until calldata builders are fork-verified.
    adapters["lifi"] = DisabledAdapter("LI.FI", "lifi_calldata_builder_todo")
    adapters["univ4"] = DisabledAdapter("UniV4", "univ4_calldata_builder_todo")
    return adapters


class _OfflineNativeRouter(QuoteAdapter):
    """Offline Native adapter that buys or sells WETH depending on direction."""

    name = "Native"

    def __init__(self, model: OfflineModel, edge_bps: float):
        self.enabled = True
        self.model = model
        self.edge_bps = edge_bps
        self.quote_symbol = "USDC"

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        dout = TOKENS[token_out]["decimals"]
        amt_in = amount_in_raw / 10 ** TOKENS[token_in]["decimals"]
        if token_out == "WETH":  # buy WETH (Template B)
            out = self.model.buy_weth(amt_in, self.edge_bps, amt_in)
            role = "WETH_BUY_SOURCE"
        elif token_in == "WETH":  # sell WETH (Template A outlet)
            out = self.model.sell_weth(amt_in, self.edge_bps, amt_in * self.model.eth_price)
            role = "WETH_SELL_OUTLET"
        else:
            return self._disabled(token_in, token_out, amount_in_raw, "native_pair_unsupported")
        return LegQuote(
            venue="Native", token_in=token_in, token_out=token_out,
            amount_in_raw=amount_in_raw, amount_out_raw=int(out * 10 ** dout),
            source="offline", fetched_at=time.time(), extra={"edge_bps": self.edge_bps, "native_role": role},
        )


class _LivePsmAdapter(QuoteAdapter):
    """LitePSM USDC<->DAI conversion.

    Calldata (sellGem/buyGem) is constructed by the executor. If an RPC is
    supplied, the adapter reads tin()/tout() once and applies the fee in quote
    space; otherwise it keeps the prior zero-fee assumption but labels it.
    """

    name = "LitePSM"

    def __init__(self, rpc_url: str = "", psm_address: str = VENUES["LITE_PSM_USDC"]):
        self.enabled = True
        self.rpc_url = rpc_url
        self.psm_address = psm_address
        self._fees_loaded = False
        self._tin_wad = 0
        self._tout_wad = 0
        self._fee_source = "assumed_zero(no_rpc)"
        self._fee_error = ""

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        if {token_in, token_out} != {"USDC", "DAI"}:
            return self._disabled(token_in, token_out, amount_in_raw, "psm_pair_unsupported")
        self._load_fees()
        fee_wad = self._tin_wad if token_in == "USDC" else self._tout_wad
        if fee_wad < 0 or fee_wad >= 10 ** 18:
            return self._disabled(token_in, token_out, amount_in_raw, f"psm_fee_invalid:{fee_wad}")

        # 1:1 across 6<->18 decimals, then apply tin/tout as a WAD fee.
        fee_num = 10 ** 18 - fee_wad
        if token_in == "USDC":
            out_raw = amount_in_raw * 10 ** 12
        else:
            out_raw = amount_in_raw // 10 ** 12
        out_raw = out_raw * fee_num // 10 ** 18
        return LegQuote(
            venue="LitePSM", token_in=token_in, token_out=token_out,
            amount_in_raw=amount_in_raw, amount_out_raw=out_raw,
            source="live", fetched_at=time.time(),
            call_target=self.psm_address,
            approve_spender=self.psm_address,
            extra={
                "tin_wad": self._tin_wad,
                "tout_wad": self._tout_wad,
                "fee_source": self._fee_source,
                "fee_error": self._fee_error,
            },
        )

    def _load_fees(self) -> None:
        if self._fees_loaded:
            return
        self._fees_loaded = True
        if not self.rpc_url:
            return
        try:
            from web3 import Web3

            w3 = Web3(Web3.HTTPProvider(self.rpc_url, request_kwargs={"timeout": 4}))
            psm = w3.eth.contract(address=w3.to_checksum_address(self.psm_address), abi=_PSM_FEE_ABI)
            self._tin_wad = int(psm.functions.tin().call())
            self._tout_wad = int(psm.functions.tout().call())
            self._fee_source = "rpc:tin/tout"
            self._fee_error = ""
        except Exception as exc:  # pragma: no cover - depends on optional RPC/web3
            self._tin_wad = 0
            self._tout_wad = 0
            self._fee_source = "assumed_zero(rpc_fee_read_failed)"
            self._fee_error = _short_error(exc)


class _LiveUniV3Adapter(QuoteAdapter):
    """Uniswap V3 QuoterV2 adapter via RPC eth_call.

    The executor already owns calldata construction. This adapter only finds
    the best amountOut across configured fee tiers and records the selected fee.
    """

    name = "UniV3"

    def __init__(
        self,
        side: str,
        rpc_url: str = "",
        fee_tiers: list[int] | None = None,
        quoter_address: str = VENUES["UNIV3_QUOTER_V2"],
    ):
        self.side = side
        self.rpc_url = rpc_url
        self.fee_tiers = fee_tiers or DEFAULT_UNIV3_FEES
        self.quoter_address = quoter_address
        self.enabled = bool(rpc_url)
        self._w3 = None
        self._quoter = None
        self._disabled_reason = "" if self.enabled else "univ3_rpc_missing(--rpc or ETH_RPC_HTTP/MULTILEG_RPC_URL)"

    async def quote_exact_in(self, token_in: str, token_out: str, amount_in_raw: int, taker: str | None) -> LegQuote:
        if token_in not in TOKENS or token_out not in TOKENS:
            return self._disabled(token_in, token_out, amount_in_raw, "univ3_token_unsupported")
        if token_in == token_out:
            return self._disabled(token_in, token_out, amount_in_raw, "univ3_same_token")
        if amount_in_raw <= 0:
            return self._disabled(token_in, token_out, amount_in_raw, "univ3_zero_amount")
        if not self.enabled:
            return self._disabled(token_in, token_out, amount_in_raw, self._disabled_reason)

        attempts = []
        best = None
        for fee in self.fee_tiers:
            try:
                amount_out, sqrt_after, ticks_crossed, gas_estimate = self._quote_fee(
                    token_in, token_out, amount_in_raw, int(fee)
                )
                row = {
                    "fee": int(fee),
                    "amount_out_raw": int(amount_out),
                    "sqrt_price_x96_after": int(sqrt_after),
                    "initialized_ticks_crossed": int(ticks_crossed),
                    "gas_estimate": int(gas_estimate),
                }
                attempts.append(row)
                if best is None or row["amount_out_raw"] > best["amount_out_raw"]:
                    best = row
            except Exception as exc:
                attempts.append({"fee": int(fee), "error": _short_error(exc)})

        if best is None or best["amount_out_raw"] <= 0:
            reasons = ",".join(
                f"{x['fee']}:{x.get('error', 'no_out')}" for x in attempts[:4]
            )
            return self._disabled(token_in, token_out, amount_in_raw, f"univ3_no_quote[{reasons}]")

        return LegQuote(
            venue="UniV3",
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=best["amount_out_raw"],
            fee_bps=best["fee"] / 100.0,
            source="live",
            fetched_at=time.time(),
            call_target=VENUES["UNIV3_ROUTER"],
            approve_spender=VENUES["UNIV3_ROUTER"],
            extra={
                "side": self.side,
                "fee": best["fee"],
                "quoter": self.quoter_address,
                "fee_results": attempts,
                "gas_estimate": best["gas_estimate"],
                "initialized_ticks_crossed": best["initialized_ticks_crossed"],
                "sqrt_price_x96_after": best["sqrt_price_x96_after"],
            },
        )

    def _quote_fee(self, token_in: str, token_out: str, amount_in_raw: int, fee: int) -> tuple[int, int, int, int]:
        quoter = self._get_quoter()
        params = (
            self._checksum(TOKENS[token_in]["address"]),
            self._checksum(TOKENS[token_out]["address"]),
            int(amount_in_raw),
            int(fee),
            0,
        )
        result = quoter.functions.quoteExactInputSingle(params).call()
        return int(result[0]), int(result[1]), int(result[2]), int(result[3])

    def _get_quoter(self):
        if self._quoter is None:
            w3 = self._get_web3()
            self._quoter = w3.eth.contract(
                address=w3.to_checksum_address(self.quoter_address),
                abi=_UNIV3_QUOTER_V2_ABI,
            )
        return self._quoter

    def _get_web3(self):
        if self._w3 is None:
            try:
                from web3 import Web3
            except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
                raise RuntimeError("web3_missing(install -r requirements.txt)") from exc
            self._w3 = Web3(Web3.HTTPProvider(self.rpc_url, request_kwargs={"timeout": 4}))
        return self._w3

    def _checksum(self, address: str) -> str:
        return self._get_web3().to_checksum_address(address)


def _short_error(exc: Exception) -> str:
    text = str(exc).replace("\n", " ").strip() or exc.__class__.__name__
    return text[:180]


def _route_contains_native(protocols: object, calldata: str = "") -> tuple[bool, list[str]]:
    try:
        from feeds.oneinch_client import route_contains_native

        return route_contains_native(protocols, calldata)
    except Exception:
        hits: list[str] = []
        compact_data = (calldata or "").lower()
        compact_data = compact_data[2:] if compact_data.startswith("0x") else compact_data
        for addr in NATIVE_ROUTE_BLOCKED_ADDRESSES:
            if addr.replace("0x", "") in compact_data:
                hits.append(f"calldata:{addr}")

        def walk(obj: object) -> None:
            if isinstance(obj, dict):
                for key, value in obj.items():
                    if isinstance(value, str):
                        lowered = value.lower()
                        if lowered in NATIVE_ROUTE_BLOCKED_ADDRESSES:
                            hits.append(f"{key}:{value}")
                        for label in NATIVE_ROUTE_BLOCKED_LABELS:
                            if label in lowered:
                                hits.append(f"{key}:{value}")
                    else:
                        walk(value)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(protocols)
        return bool(hits), sorted(set(hits))


def _route_contains_denied_dex(
    protocols: object,
    patterns: tuple[str, ...] = AGGREGATOR_DENIED_DEX_PATTERNS,
) -> tuple[bool, list[str]]:
    """Detect aggregator venues that are proven non-executable for this taker."""
    if not patterns:
        return False, []
    hits: list[str] = []

    def normalized(value: str) -> str:
        return "".join(ch for ch in value.lower() if ch.isalnum())

    def check_value(key: str, value: str) -> None:
        norm = normalized(value)
        for pattern in patterns:
            if pattern and pattern in norm:
                hits.append(f"{key}:{value}")
                break

    def walk(obj: object) -> None:
        if isinstance(obj, dict):
            dex_protocol = obj.get("dexProtocol")
            if isinstance(dex_protocol, dict):
                name = dex_protocol.get("dexName") or dex_protocol.get("name")
                if isinstance(name, str):
                    check_value("dexName", name)
            for key, value in obj.items():
                if isinstance(value, str):
                    check_value(str(key), value)
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(protocols)
    return bool(hits), sorted(set(hits))


def _build_aggregator_providers(names: str) -> list[object]:
    providers: list[object] = []
    for raw_name in names.split(","):
        name = raw_name.strip().lower()
        if not name:
            continue
        try:
            if name in ("1inch", "oneinch"):
                from feeds.oneinch_client import OneInchClient

                providers.append(OneInchClient())
            elif name in ("0x", "zerox"):
                from feeds.zerox_client import ZeroXClient

                providers.append(ZeroXClient())
            elif name == "okx":
                from feeds.okx_client import build_okx_provider_from_env

                providers.append(build_okx_provider_from_env())
            else:
                logger.warning("Aggregator provider skipped: unknown provider %s", raw_name)
        except Exception as exc:
            logger.warning("Aggregator provider skipped: %s unavailable: %s", raw_name, exc)
    return providers


# ─── Diagnostics output ──────────────────────────────────────────────────────

def _candidate_row(c: Candidate) -> dict:
    return {
        "family": c.family,
        "variant": c.variant,
        "shape_id": c.shape_id,
        "stable_to_dai_shape": c.stable_to_dai_shape,
        "dai_to_weth_shape": c.dai_to_weth_shape,
        "native_outlet_shape": c.native_outlet_shape,
        "route_policy": c.route_policy,
        "aggregator_count": c.aggregator_count,
        "estimated_quote_calls": c.estimated_quote_calls,
        "uses_psm": c.uses_psm,
        "uses_univ3_buy": c.uses_univ3_buy,
        "uses_aggregator_buy": c.uses_aggregator_buy,
        "pruned_by_policy": c.pruned_by_policy,
        "policy_reason": c.policy_reason,
        "size_label": c.size_label,
        "size_usdc": c.size_usdc,
        "route": c.route_summary(),
        "native_leg": c.native_leg_present,
        "native_role": c.native_leg_role,
        "native_notional_usdc": round(c.native_notional_usdc, 4),
        "native_share_bps": round(c.native_share_bps, 1),
        "graph_shape": c.graph_shape,
        "gross_edge_usdc": round(c.gross_edge_usdc, 4),
        "gas_units": c.gas_units,
        "gas_cost_usdc": round(c.gas_cost_usdc, 4),
        "priority_fee_usdc": round(c.priority_fee_usdc, 4),
        "base_fee_gwei": round(c.base_fee_gwei, 6),
        "eth_price_usdc": round(c.eth_price_usdc, 6),
        "gas_model_source": c.gas_model_source,
        "bribe_usdc": round(c.bribe_usdc, 4),
        "margin_usdc": round(c.margin_usdc, 4),
        "net_profit_usdc": round(c.net_profit_usdc, 4),
        "quote_age_ms": round(c.quote_age_ms, 1),
        "working_capital_usdc": round(c.working_capital_raw / 10 ** TOKENS[c.flash_token]["decimals"], 2),
        "working_capital_raw": c.working_capital_raw,
        "flash_token": c.flash_token,
        "executable": c.executable,
        "rejected": c.rejected,
        "reject_reason": c.reject_reason,
        "profit_basket_usdc": {k: round(v, 4) for k, v in c.profit_basket_usdc.items()},
        "profit_basket_raw": c.profit_basket_raw,
        "legs": [
            {
                "venue": lg.venue, "in": lg.token_in, "out": lg.token_out,
                "amount_in_raw": lg.amount_in_raw, "amount_out_raw": lg.amount_out_raw,
                "amount_in": round(lg.amt_in(), 6), "amount_out": round(lg.amt_out(), 6),
                "source": lg.source, "disabled_reason": lg.disabled_reason,
                "call_target": lg.call_target,
                "approve_spender": lg.approve_spender,
                "value_wei": lg.value_wei,
                "calldata": lg.calldata,
                "extra": lg.extra,
            }
            for lg in c.legs
        ],
    }


def _compact_json_value(value, depth: int = 0):
    if depth > 6:
        return "<truncated>"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k).lower()
            if key in {"calldata", "data", "txdata", "transactiondata", "firm_quote_calldata"}:
                out[k] = "<stripped>"
                continue
            out[k] = _compact_json_value(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_compact_json_value(item, depth + 1) for item in value]
    if isinstance(value, str) and value.startswith("0x") and len(value) > 160:
        return f"<stripped_hex:{len(value)}>"
    return value


def _leg_route_summary(lg: LegQuote) -> dict:
    return {
        "venue": lg.venue,
        "in": lg.token_in,
        "out": lg.token_out,
        "amount_in_raw": lg.amount_in_raw,
        "amount_out_raw": lg.amount_out_raw,
        "amount_in": round(lg.amt_in(), 6),
        "amount_out": round(lg.amt_out(), 6),
        "source": lg.source,
        "disabled_reason": lg.disabled_reason,
        "call_target": lg.call_target,
        "approve_spender": lg.approve_spender,
        "value_wei": lg.value_wei,
        "calldata": "<stripped>",
        "extra": _compact_json_value(lg.extra),
    }


def _compact_candidate_row(c: Candidate) -> dict:
    row = _candidate_row(c)
    row["diagnostic_mode"] = "compact_route_summary"
    row["calldata_stripped"] = True
    row["full_candidate_required_for_submit"] = bool(c.net_profit_usdc > 0)
    row["legs"] = [_leg_route_summary(lg) for lg in c.legs]
    return row


def _should_write_full_candidate(c: Candidate, jsonl_mode: str) -> bool:
    mode = (jsonl_mode or "auto").strip().lower()
    if mode == "full":
        return True
    if mode == "compact":
        return False
    return bool(c.net_profit_usdc > 0)


def write_diagnostics(
    candidates: list[Candidate],
    out_csv: Optional[str],
    out_jsonl: Optional[str],
    jsonl_mode: str = "auto",
) -> None:
    rows = [_candidate_row(c) for c in candidates]
    if out_jsonl:
        Path(out_jsonl).parent.mkdir(parents=True, exist_ok=True)
        with open(out_jsonl, "w") as f:
            for c, r in zip(candidates, rows):
                if _should_write_full_candidate(c, jsonl_mode):
                    r = dict(r)
                    r["diagnostic_mode"] = "full_executable_candidate"
                    r["calldata_stripped"] = False
                else:
                    r = _compact_candidate_row(c)
                f.write(json.dumps(r) + "\n")
        logger.info("Wrote JSONL diagnostics: %s (mode=%s)", out_jsonl, jsonl_mode)
    if out_csv:
        Path(out_csv).parent.mkdir(parents=True, exist_ok=True)
        flat_fields = [
            "family", "variant", "shape_id", "stable_to_dai_shape", "dai_to_weth_shape",
            "native_outlet_shape", "route_policy", "aggregator_count", "estimated_quote_calls",
            "uses_psm", "uses_univ3_buy", "uses_aggregator_buy", "pruned_by_policy",
            "policy_reason", "size_label", "size_usdc", "route", "native_leg", "gross_edge_usdc",
            "native_role", "native_notional_usdc", "native_share_bps", "graph_shape",
            "gas_units", "gas_cost_usdc", "priority_fee_usdc", "base_fee_gwei", "eth_price_usdc",
            "gas_model_source", "bribe_usdc", "margin_usdc", "net_profit_usdc",
            "quote_age_ms", "working_capital_usdc", "flash_token", "executable", "rejected", "reject_reason",
        ]
        with open(out_csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=flat_fields)
            w.writeheader()
            for r in rows:
                w.writerow({k: r[k] for k in flat_fields})
        logger.info("Wrote CSV diagnostics: %s", out_csv)


def write_shape_summary(candidates: list[Candidate], out_summary_json: Optional[str], candidate_jsonl: str = "") -> None:
    if not out_summary_json:
        return
    groups: dict[str, dict] = {}
    for idx, cand in enumerate(candidates):
        shape_id = cand.shape_id or cand.variant or "unknown"
        group = groups.setdefault(shape_id, {
            "shape_id": shape_id,
            "family": cand.family,
            "stable_to_dai_shape": cand.stable_to_dai_shape,
            "dai_to_weth_shape": cand.dai_to_weth_shape,
            "native_outlet_shape": cand.native_outlet_shape,
            "route_policy": cand.route_policy,
            "candidate_count": 0,
            "viable_count": 0,
            "executable_count": 0,
            "aggregator_count": cand.aggregator_count,
            "estimated_quote_calls": cand.estimated_quote_calls,
            "uses_psm": cand.uses_psm,
            "uses_univ3_buy": cand.uses_univ3_buy,
            "uses_aggregator_buy": cand.uses_aggregator_buy,
            "best_candidate_index": None,
            "best_net_profit_usdc": None,
            "best_size_usdc": None,
            "best_route": "",
            "max_net_profit_usdc": None,
            "avg_net_profit_usdc": 0.0,
            "avg_quote_age_ms": 0.0,
            "_net_sum": 0.0,
            "_age_sum": 0.0,
            "_reject_reasons": Counter(),
        })
        group["candidate_count"] += 1
        group["executable_count"] += int(bool(cand.executable))
        group["_net_sum"] += cand.net_profit_usdc
        group["_age_sum"] += cand.quote_age_ms
        if cand.rejected:
            group["_reject_reasons"][cand.reject_reason or "rejected"] += 1
        else:
            group["viable_count"] += 1
        if group["max_net_profit_usdc"] is None or cand.net_profit_usdc > group["max_net_profit_usdc"]:
            group["max_net_profit_usdc"] = cand.net_profit_usdc
        if not cand.rejected and (
            group["best_net_profit_usdc"] is None or cand.net_profit_usdc > group["best_net_profit_usdc"]
        ):
            group["best_candidate_index"] = idx
            group["best_net_profit_usdc"] = cand.net_profit_usdc
            group["best_size_usdc"] = cand.size_usdc
            group["best_route"] = cand.route_summary()

    shape_rows = []
    for group in groups.values():
        n = max(1, group["candidate_count"])
        group["avg_net_profit_usdc"] = round(group["_net_sum"] / n, 6)
        group["avg_quote_age_ms"] = round(group["_age_sum"] / n, 1)
        group["max_net_profit_usdc"] = round(group["max_net_profit_usdc"] or 0.0, 6)
        if group["best_net_profit_usdc"] is not None:
            group["best_net_profit_usdc"] = round(group["best_net_profit_usdc"], 6)
        group["reject_reasons"] = dict(group["_reject_reasons"])
        del group["_net_sum"]
        del group["_age_sum"]
        del group["_reject_reasons"]
        if candidate_jsonl and group["best_candidate_index"] is not None:
            group["fork_replay_hint"] = (
                "python3 -m executor.multileg_morpho_native_fork_replay "
                f"--candidate-jsonl {candidate_jsonl} --candidate-index {group['best_candidate_index']}"
            )
        shape_rows.append(group)

    shape_rows.sort(key=lambda g: (g["viable_count"] <= 0, -(g["best_net_profit_usdc"] or -10**18), g["shape_id"]))
    best = next((g for g in shape_rows if g["best_candidate_index"] is not None), None)
    summary = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "candidate_jsonl": candidate_jsonl,
        "candidate_count": len(candidates),
        "viable_count": sum(1 for c in candidates if not c.rejected),
        "shape_count": len(shape_rows),
        "best_shape_id": best["shape_id"] if best else "",
        "best_candidate_index": best["best_candidate_index"] if best else None,
        "best_net_profit_usdc": best["best_net_profit_usdc"] if best else None,
        "best_fork_replay_hint": best.get("fork_replay_hint", "") if best else "",
        "shapes": shape_rows,
    }
    Path(out_summary_json).parent.mkdir(parents=True, exist_ok=True)
    with open(out_summary_json, "w") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
    logger.info("Wrote shape summary: %s", out_summary_json)


def print_table(candidates: list[Candidate]) -> None:
    print(f"\n{'fam':<3} {'size':>9} {'net$':>10} {'gross$':>10} {'gas$':>8} {'bribe$':>8} "
          f"{'age_ms':>7} {'calls':>5} {'exec':>5}  shape / route / reason")
    print("-" * 140)
    for c in sorted(candidates, key=lambda x: (x.rejected, -x.net_profit_usdc)):
        status = c.reject_reason if c.rejected else "OK"
        print(f"{c.family:<3} {c.size_usdc:>9,.0f} {c.net_profit_usdc:>10.2f} {c.gross_edge_usdc:>10.2f} "
              f"{c.gas_cost_usdc:>8.2f} {c.bribe_usdc:>8.2f} {c.quote_age_ms:>7.0f} "
              f"{c.estimated_quote_calls:>5} {str(c.executable):>5}  {c.shape_id or '-'}  "
              f"{c.route_summary()}  [{status}]")


# ─── CLI ─────────────────────────────────────────────────────────────────────

def _parse_size_grid(s: str | None) -> list[float] | None:
    if not s:
        return None
    return [float(x.strip()) for x in s.split(",") if x.strip()]


def _parse_fee_tiers(s: str | None) -> list[int]:
    if not s:
        return DEFAULT_UNIV3_FEES
    fees = [int(x.strip()) for x in s.split(",") if x.strip()]
    return fees or DEFAULT_UNIV3_FEES


def _parse_token_tuple(s: str | None) -> tuple[str, ...]:
    out: list[str] = []
    for raw in (s or "").split(","):
        sym = raw.strip().upper()
        if sym in ("USDC", "USDT") and sym not in out:
            out.append(sym)
    return tuple(out)


def _parse_string_tuple(s: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in (s or "").split(",") if x.strip())


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Multi-leg Morpho/Native shadow detector (Template Family A/B/AN/AR/NW/NU).")
    p.add_argument("--offline", action="store_true", default=os.environ.get("MULTILEG_OFFLINE", "1") == "1",
                   help="Use synthetic pricing (no network). Default on for safe shadow runs.")
    p.add_argument("--live", dest="offline", action="store_false", help="Use live adapters (requires flags below).")
    p.add_argument("--families", default="A,B", help="Comma list of template families to scan (A,B,AN,AR,NW,NU).")
    p.add_argument("--size-grid", default=os.environ.get("MULTILEG_SIZE_GRID", ""),
                   help=("Comma list of stable sizes for A/B/NU, or WETH sizes for AN/AR/NW, "
                         "e.g. 5,10,15,20,25,30,40,50,60,80,100,150"))
    p.add_argument("--eth-price", type=float, default=float(os.environ.get("MULTILEG_ETH_PRICE", "3000")))
    p.add_argument("--gas-units", type=int, default=int(os.environ.get("MULTILEG_GAS_UNITS", "1500000")))
    p.add_argument("--base-fee-gwei", type=float, default=float(os.environ.get("MULTILEG_BASE_FEE_GWEI", "5")))
    p.add_argument("--priority-fee-gwei", type=float, default=float(os.environ.get("MULTILEG_PRIORITY_GWEI", "0")))
    p.add_argument("--use-latest-base-fee", action="store_true",
                   default=os.environ.get("MULTILEG_USE_LATEST_BASE_FEE", "0").lower() not in ("0", "false", "no", "off", ""),
                   help="Use latest block baseFeePerGas from --rpc when available.")
    p.add_argument("--eth-price-mode", choices=("static", "native_mid"),
                   default=os.environ.get("MULTILEG_ETH_PRICE_MODE", "static"),
                   help="Use static --eth-price or live Native orderbook mid after refresh.")
    p.add_argument("--dynamic-gas-from-aggregator", action="store_true",
                   default=os.environ.get("MULTILEG_DYNAMIC_GAS_FROM_AGGREGATOR", "0").lower() not in ("0", "false", "no", "off", ""),
                   help="Estimate total detector gas from DexAggregator/OKX swap gas estimate.")
    p.add_argument("--agg-gas-multiplier", type=float,
                   default=float(os.environ.get("MULTILEG_AGG_GAS_MULTIPLIER", "1.3")),
                   help="Multiplier applied to aggregator swap gas estimate when dynamic gas is enabled.")
    p.add_argument("--agg-gas-overhead", type=int,
                   default=int(os.environ.get("MULTILEG_AGG_GAS_OVERHEAD", "0")),
                   help="Fixed gas units added after applying --agg-gas-multiplier.")
    p.add_argument("--min-dynamic-gas-units", type=int,
                   default=int(os.environ.get("MULTILEG_MIN_DYNAMIC_GAS_UNITS", "0")),
                   help="Optional floor for dynamic total gas units; 0 disables.")
    p.add_argument("--bribe-share", type=float, default=float(os.environ.get("MULTILEG_BRIBE_SHARE", "0.5")))
    p.add_argument("--min-net-usdc", type=float, default=float(os.environ.get("MULTILEG_MIN_NET_USDC", "0")))
    p.add_argument("--anchored-margin-usdc", type=float,
                   default=float(os.environ.get("MULTILEG_ANCHORED_MARGIN_USDC", "5")),
                   help="Native-anchored post-bribe safety margin in USDC/USDT terms.")
    p.add_argument("--min-native-notional-usdc", type=float,
                   default=float(os.environ.get("MULTILEG_MIN_NATIVE_NOTIONAL_USDC", "2000")))
    p.add_argument("--min-native-share-bps", type=float,
                   default=float(os.environ.get("MULTILEG_MIN_NATIVE_SHARE_BPS", "5000")))
    p.add_argument("--quote-max-age-ms", type=float, default=float(os.environ.get("MULTILEG_QUOTE_MAX_AGE_MS", "2000")))
    p.add_argument("--taker", default=os.environ.get("MULTILEG_TAKER", ""))
    p.add_argument("--family-a-input-tokens", default=os.environ.get("MULTILEG_FAMILY_A_INPUT_TOKENS", ""),
                   help=("Optional comma list for Family A stable inputs, e.g. USDT,USDC. "
                         "Blank keeps the current Native quote token only."))
    p.add_argument("--route-policy", choices=[ROUTE_POLICY_SHADOW, ROUTE_POLICY_HOT],
                   default=os.environ.get("MULTILEG_ROUTE_POLICY", ROUTE_POLICY_SHADOW),
                   help="shadow enumerates research shapes; hot prunes to selected/low-latency shapes.")
    p.add_argument("--hot-shapes", default=os.environ.get("MULTILEG_HOT_SHAPES", ""),
                   help="Comma list of exact shape_id values to allow in --route-policy hot.")
    p.add_argument("--max-quote-calls", type=int, default=int(os.environ.get("MULTILEG_MAX_QUOTE_CALLS", "0")),
                   help="Optional per-shape quote call budget; 0 disables. Hot mode defaults to 3 when unset.")
    p.add_argument("--max-aggregator-legs", type=int, default=int(os.environ.get("MULTILEG_MAX_AGGREGATOR_LEGS", "-1")),
                   help="Optional per-shape DexAggregator leg cap; -1 disables. Hot mode defaults to 1 when unset.")
    p.add_argument("--rpc", default=os.environ.get("MULTILEG_RPC_URL", os.environ.get("ETH_RPC_HTTP", "")),
                   help="Read-only Ethereum RPC for live quote adapters; never used for signing.")
    # offline edge knobs (bps)
    p.add_argument("--buy-edge-bps", type=float, default=8.0, help="offline: WETH buy discount vs mid")
    p.add_argument("--sell-edge-bps", type=float, default=8.0, help="offline: WETH sell premium vs mid (Uni)")
    p.add_argument("--native-edge-bps", type=float, default=12.0, help="offline: Native depth edge vs mid")
    # live enables
    p.add_argument("--enable-native", action="store_true")
    p.add_argument("--enable-psm", action="store_true")
    p.add_argument("--enable-univ3", action="store_true")
    p.add_argument("--enable-aggregator", action="store_true",
                   help="Enable executable aggregator swap quotes for bounded legs.")
    p.add_argument("--agg-providers", default=os.environ.get("MULTILEG_AGG_PROVIDERS", "1inch,0x,okx"),
                   help="Comma list of aggregator providers to try for exact swap calldata.")
    p.add_argument("--agg-slippage-bps", type=int, default=int(os.environ.get("MULTILEG_AGG_SLIPPAGE_BPS", "0")),
                   help="Slippage bps passed to aggregator executable swap endpoints.")
    p.add_argument("--agg-detector-floor-slippage-bps", type=int,
                   default=(
                       int(os.environ["MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS"])
                       if os.environ.get("MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS") not in (None, "")
                       else None
                   ),
                   help="Optional slippage bps used only for detector amountOut floor/net. Defaults to --agg-slippage-bps.")
    p.add_argument("--agg-floor-buffer-bps", type=int,
                   default=int(os.environ.get("MULTILEG_OKX_FLOOR_BUFFER_BPS", "0")),
                   help="Extra conservative bps subtracted from aggregator quoted amountOut in diagnostics.")
    p.add_argument("--univ3-fees", default=os.environ.get("MULTILEG_UNIV3_FEES", "500,3000,10000"),
                   help="Comma list of Uni V3 fee tiers to test, e.g. 500,3000,10000.")
    p.add_argument("--native-quote-symbol", default=os.environ.get("MULTILEG_NATIVE_QUOTE_SYMBOL", "USDT"))
    # output
    p.add_argument("--out-csv", default=os.environ.get("MULTILEG_OUT_CSV", "diagnostics/multileg_candidates.csv"))
    p.add_argument("--out-jsonl", default=os.environ.get("MULTILEG_OUT_JSONL", "diagnostics/multileg_candidates.jsonl"))
    p.add_argument("--jsonl-mode", default=os.environ.get("MULTILEG_JSONL_MODE", "auto"),
                   choices=("auto", "compact", "full"),
                   help="JSONL payload mode. auto keeps full calldata for detector-positive net candidates; compact strips all calldata; full preserves legacy full rows.")
    p.add_argument("--out-summary-json", default=os.environ.get("MULTILEG_OUT_SUMMARY_JSON", "diagnostics/multileg_shape_summary.json"))
    p.add_argument("--quiet", action="store_true")
    return p


async def run(args) -> list[Candidate]:
    model = OfflineModel(eth_price=args.eth_price)
    adapters = build_adapters(args, model)

    # Activate live Native orderbook refresh if needed.
    nat = adapters.get("native")
    if isinstance(nat, NativeQuoteAdapter) and nat.enabled:
        await nat.refresh()

    eth_price = float(args.eth_price)
    if args.eth_price_mode == "native_mid":
        eth_price = _native_mid_eth_price_usdc(nat) or eth_price

    base_fee_gwei = float(args.base_fee_gwei)
    if args.use_latest_base_fee:
        base_fee_gwei = _latest_base_fee_gwei(args.rpc) or base_fee_gwei

    valuation = Valuation(eth_price_usdc=eth_price)
    gas = GasModel(
        gas_units=args.gas_units,
        base_fee_gwei=base_fee_gwei,
        priority_fee_gwei=args.priority_fee_gwei,
        eth_price_usdc=eth_price,
        dynamic_from_aggregator=args.dynamic_gas_from_aggregator,
        aggregator_gas_multiplier=args.agg_gas_multiplier,
        aggregator_gas_overhead=args.agg_gas_overhead,
        min_dynamic_gas_units=args.min_dynamic_gas_units,
    )
    detector = MultiLegDetector(
        adapters=adapters,
        valuation=valuation,
        gas_model=gas,
        size_grid_usdc=_parse_size_grid(args.size_grid),
        taker=args.taker or None,
        quote_max_age_ms=args.quote_max_age_ms,
        bribe_share=args.bribe_share,
        min_net_profit_usdc=args.min_net_usdc,
        anchored_margin_usdc=args.anchored_margin_usdc,
        min_native_notional_usdc=args.min_native_notional_usdc,
        min_native_share_bps=args.min_native_share_bps,
        family_a_input_tokens=_parse_token_tuple(args.family_a_input_tokens),
        route_policy=args.route_policy,
        hot_shapes=_parse_string_tuple(args.hot_shapes),
        max_quote_calls=args.max_quote_calls,
        max_aggregator_legs=args.max_aggregator_legs,
    )
    families = tuple(x.strip().upper() for x in args.families.split(",") if x.strip())
    try:
        candidates = await detector.scan(families=families)
        return candidates
    finally:
        closed: set[int] = set()
        for adapter in adapters.values():
            if id(adapter) in closed:
                continue
            closed.add(id(adapter))
            close = getattr(adapter, "close", None)
            if close is not None:
                await close()


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mode = "OFFLINE(synthetic)" if args.offline else "LIVE(adapters)"
    logger.info("Multi-leg shadow detector starting | mode=%s | shadow-only, no submit", mode)
    candidates = asyncio.run(run(args))
    if not args.quiet:
        print_table(candidates)
    write_diagnostics(candidates, args.out_csv, args.out_jsonl, args.jsonl_mode)
    write_shape_summary(candidates, args.out_summary_json, args.out_jsonl)
    ok = [c for c in candidates if not c.rejected]
    logger.info("Scan complete: %d candidates, %d viable (shadow).", len(candidates), len(ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
