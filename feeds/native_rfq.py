"""
native_rfq.py - Native RFQ orderbook client.

Polls Native's /orderbook endpoint for WETH/USDT price levels.
Computes VWAP at arbitrary trade sizes from orderbook levels.

Orderbook format (from API):
  WETH/USDT bid entry  → levels = [[weth_size, usdt_per_weth], ...]
    Meaning: market makers willing to BUY this much WETH at this price.
    You SELL WETH here.

  USDT/WETH bid entry  → levels = [[usdt_size, weth_per_usdt], ...]
    Meaning: market makers willing to BUY this much USDT at this price.
    You SELL USDT (= BUY WETH) here.

NOTE on firm-quote:
  The /firm-quote endpoint returns signed, on-chain-executable quote data.
  Exact parameter format TBD — needs confirmation from Native team.
  It is used only at execution time (not for monitoring).
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import aiohttp

from config.settings import (
    NATIVE_API_KEY, NATIVE_API_BASE, NATIVE_CHAIN,
    WETH_ADDRESS, USDT_ADDRESS, USDT_DECIMALS,
)

logger = logging.getLogger(__name__)


# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class OBLevel:
    """Single price level from Native orderbook."""
    size: float   # base token amount (WETH or USDT, human-readable)
    price: float  # quote token per base token (USDT/WETH or WETH/USDT)


@dataclass
class NativeOrderbook:
    """
    Parsed snapshot of the Native WETH/USDT orderbook.

    weth_bid_levels : you can SELL WETH here   [[weth, usdt_per_weth], ...]
    usdt_bid_levels : you can BUY  WETH here   [[usdt, weth_per_usdt], ...]
    """
    weth_bid_levels: List[OBLevel] = field(default_factory=list)
    usdt_bid_levels: List[OBLevel] = field(default_factory=list)
    timestamp: float = 0.0

    def best_sell_price(self) -> float:
        """Best (highest) USDT/WETH price you can sell WETH at."""
        return self.weth_bid_levels[0].price if self.weth_bid_levels else 0.0

    def best_buy_price(self) -> float:
        """Best (lowest) USDT/WETH price you can buy WETH at (1/weth_per_usdt)."""
        if not self.usdt_bid_levels:
            return 0.0
        return 1.0 / self.usdt_bid_levels[0].price if self.usdt_bid_levels[0].price > 0 else 0.0

    def spread_bps(self) -> float:
        """Bid-ask spread in basis points."""
        sell = self.best_sell_price()
        buy  = self.best_buy_price()
        if sell <= 0 or buy <= 0:
            return 0.0
        mid = (sell + buy) / 2
        return abs(buy - sell) / mid * 10_000


@dataclass
class FirmQuote:
    """
    Executable quote from Native /firm-quote.

    Key fields for arbitrage profit calculation:
      amount_in_raw  : token_in  amount in raw units (USDT=6dec, WETH=18dec)
      amount_out_raw : token_out amount in raw units
      router         : Native Router contract address  (from txRequest.target)
      calldata       : full calldata to submit         (from txRequest.calldata)
      value          : ETH value to send (usually 0)   (from txRequest.value)
      expiry         : unix timestamp (from orders[0].deadlineTimestamp)

    Human-readable helpers:
      amount_in_human  : amount_in_raw  / 10**token_in_decimals
      amount_out_human : amount_out_raw / 10**token_out_decimals
    """
    token_in:         str
    token_out:        str
    amount_in_raw:    int    # raw units
    amount_out_raw:   int    # raw units
    amount_in_human:  float
    amount_out_human: float
    router:           str    # Native Router (txRequest.target)
    calldata:         str    # hex calldata  (txRequest.calldata)
    value:            int    # wei to send   (txRequest.value, usually 0)
    expiry:           int    # unix timestamp
    fetched_at:        float  # local time.time() when quote response was received
    raw:              dict   = field(default_factory=dict)


# ─── Client ───────────────────────────────────────────────────────────────────

class NativeRFQClient:
    """
    Async client for the Native RFQ API.

    Usage:
        client = NativeRFQClient()
        await client.update_orderbook()
        result = client.compute_sell_weth_vwap(10.0)   # sell 10 WETH
        result = client.compute_buy_weth_vwap(10.0)    # buy  10 WETH
    """

    def __init__(
        self,
        quote_address: str = USDT_ADDRESS,
        quote_symbol: str = "USDT",
        quote_decimals: int = USDT_DECIMALS,
    ):
        self._api_key  = NATIVE_API_KEY
        self._base_url = NATIVE_API_BASE
        self._headers  = {"apiKey": self._api_key}
        self.quote_address = quote_address
        self.quote_symbol = quote_symbol
        self.quote_decimals = quote_decimals
        self._session: Optional[aiohttp.ClientSession] = None
        self._orderbook: Optional[NativeOrderbook] = None
        self._lock = asyncio.Lock()

    # ── Session management ────────────────────────────────────────────────────

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=5.0)
            # Use Google DNS (8.8.8.8) to bypass home-router CNAME resolution failures
            try:
                resolver = aiohttp.AsyncResolver(nameservers=["8.8.8.8", "8.8.4.4"])
                connector = aiohttp.TCPConnector(resolver=resolver)
            except RuntimeError:
                connector = None  # aiodns not installed; fall back to system DNS
            self._session = aiohttp.ClientSession(timeout=timeout, connector=connector)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # ── Orderbook fetching ────────────────────────────────────────────────────

    async def fetch_orderbook(self) -> NativeOrderbook:
        """Fetch fresh WETH/quote orderbook from Native API."""
        session = await self._get_session()
        url     = f"{self._base_url}/orderbook"
        params  = {"chain": NATIVE_CHAIN}

        async with session.get(url, headers=self._headers, params=params) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)

        ob = self._parse_orderbook(data)
        logger.debug(
            f"Orderbook fetched: sell_best={ob.best_sell_price():.2f} "
            f"buy_best={ob.best_buy_price():.2f} spread={ob.spread_bps():.1f}bps"
        )
        return ob

    def _parse_orderbook(self, data: list) -> NativeOrderbook:
        """
        Parse raw API response.

        API returns a list of entries, each with:
          base_address, quote_address, side, levels: [[size, price], ...]

        WETH/USDT bid  → sell WETH levels   (size=WETH, price=USDT/WETH)
        USDT/WETH bid  → buy  WETH levels   (size=USDT, price=WETH/USDT)
        """
        weth_lower = WETH_ADDRESS.lower()
        quote_lower = self.quote_address.lower()
        weth_bid: List[OBLevel] = []
        usdt_bid: List[OBLevel] = []

        for entry in data:
            base  = entry.get("base_address",  "").lower()
            quote = entry.get("quote_address", "").lower()
            side  = entry.get("side", "")
            if side != "bid":
                continue

            levels = [OBLevel(size=lvl[0], price=lvl[1]) for lvl in entry.get("levels", [])]

            if base == weth_lower and quote == quote_lower:
                # You sell WETH here; levels = [[weth_qty, quote_price], ...]
                weth_bid = levels
            elif base == quote_lower and quote == weth_lower:
                # You sell quote token (buy WETH) here; levels = [[quote_qty, weth_price], ...]
                usdt_bid = levels

        return NativeOrderbook(
            weth_bid_levels=weth_bid,
            usdt_bid_levels=usdt_bid,
            timestamp=time.time(),
        )

    async def update_orderbook(self) -> NativeOrderbook:
        """Fetch and cache the latest orderbook. Thread-safe."""
        ob = await self.fetch_orderbook()
        async with self._lock:
            self._orderbook = ob
        return ob

    @property
    def orderbook(self) -> Optional[NativeOrderbook]:
        return self._orderbook

    # ── VWAP computation ──────────────────────────────────────────────────────

    def compute_sell_weth_vwap(
        self,
        amount_weth: float,
        ob: Optional[NativeOrderbook] = None,
    ) -> Optional[Tuple[float, float]]:
        """
        VWAP for SELLING amount_weth WETH to Native.
        Walks WETH/USDT bid levels (best price first).

        Returns (total_usdt_received, vwap_usdt_per_weth) or None.
        """
        book = ob or self._orderbook
        if not book or not book.weth_bid_levels:
            return None

        remaining  = amount_weth
        total_usdt = 0.0

        for level in book.weth_bid_levels:
            if remaining <= 1e-12:
                break
            fill        = min(remaining, level.size)
            total_usdt += fill * level.price
            remaining  -= fill

        if remaining > 1e-9:
            return None  # insufficient liquidity

        return total_usdt, total_usdt / amount_weth

    def compute_buy_weth_vwap(
        self,
        amount_weth: float,
        ob: Optional[NativeOrderbook] = None,
    ) -> Optional[Tuple[float, float]]:
        """
        VWAP for BUYING amount_weth WETH from Native (spending USDT).
        Walks USDT/WETH bid levels: each level has [usdt_qty, weth_per_usdt].

        Returns (total_usdt_spent, vwap_usdt_per_weth) or None.
        """
        book = ob or self._orderbook
        if not book or not book.usdt_bid_levels:
            return None

        remaining_weth = amount_weth
        total_usdt     = 0.0

        for level in book.usdt_bid_levels:
            if remaining_weth <= 1e-12:
                break
            # WETH available at this level
            weth_avail  = level.size * level.price
            fill_weth   = min(remaining_weth, weth_avail)
            # USDT needed: fill_weth / weth_per_usdt = fill_weth * (usdt/weth)
            usdt_needed = fill_weth / level.price if level.price > 0 else 0.0
            total_usdt    += usdt_needed
            remaining_weth -= fill_weth

        if remaining_weth > 1e-9:
            return None

        return total_usdt, total_usdt / amount_weth

    def get_vwap(self, amount_weth: float, side: str) -> Optional[Dict]:
        """
        Unified interface matching UniswapV3Monitor.get_vwap().

        side: 'ask' = buy WETH (spend USDT), 'bid' = sell WETH (receive USDT)
        Returns dict: {side, amount_weth, vwap, total_usdt} or None.
        """
        if side == "bid":
            result = self.compute_sell_weth_vwap(amount_weth)
        elif side == "ask":
            result = self.compute_buy_weth_vwap(amount_weth)
        else:
            raise ValueError(f"side must be 'ask' or 'bid', got {side!r}")

        if result is None:
            return None
        total_usdt, vwap = result
        return {"side": side, "amount_weth": amount_weth,
                "vwap": vwap, "total_usdt": total_usdt}

    # ── Firm quote (execution only) ───────────────────────────────────────────

    async def get_firm_quote(
        self,
        token_in: str,
        token_out: str,
        amount_raw: int,   # raw units of token_in (wei for WETH, 6-dec for USDT)
        taker: str,        # taker address = our arbitrage contract
    ) -> FirmQuote:
        """
        Fetch an on-chain-executable firm quote from Native.
        Valid for ~15s (orders[].deadlineTimestamp). Call immediately before tx.

        API: GET /firm-quote?from_address=&src_chain=ethereum&dst_chain=ethereum
                             &token_in=&token_out=&amount_wei=<raw_units>

        The response txRequest.target IS the Native Router contract address.
        """
        from config.settings import WETH_ADDRESS, WETH_DECIMALS

        session = await self._get_session()
        url     = f"{self._base_url}/firm-quote"
        params  = {
            "from_address": taker,
            "src_chain":    NATIVE_CHAIN,
            "dst_chain":    NATIVE_CHAIN,
            "token_in":     token_in,
            "token_out":    token_out,
            "amount_wei":   str(amount_raw),   # confirmed: Native docs use amount_wei
        }

        async with session.get(url, headers=self._headers, params=params) as resp:
            resp.raise_for_status()
            raw = await resp.json(content_type=None)
        fetched_at = time.time()

        if not raw.get("success", False):
            raise ValueError(f"Native firm-quote error: {raw.get('errorMessage', raw)}")

        # Determine decimals for each token
        in_dec = WETH_DECIMALS if token_in.lower() == WETH_ADDRESS.lower() else self.quote_decimals
        out_dec = WETH_DECIMALS if token_out.lower() == WETH_ADDRESS.lower() else self.quote_decimals

        amount_in_raw  = int(raw.get("amountIn",  "0"))
        amount_out_raw = int(raw.get("amountOut", "0"))

        tx_req   = raw.get("txRequest", {})
        router   = tx_req.get("target", "")
        calldata = tx_req.get("calldata", "0x")
        value    = int(tx_req.get("value", "0"), 16) if tx_req.get("value", "0").startswith("0x") \
                   else int(tx_req.get("value", "0"))

        # Expiry from first order
        orders = raw.get("orders", [])
        expiry = int(orders[0]["deadlineTimestamp"]) if orders else 0

        return FirmQuote(
            token_in=token_in,
            token_out=token_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=amount_out_raw,
            amount_in_human=amount_in_raw   / (10 ** in_dec),
            amount_out_human=amount_out_raw / (10 ** out_dec),
            router=router,
            calldata=calldata,
            value=value,
            expiry=expiry,
            fetched_at=fetched_at,
            raw=raw,
        )

    # ── Background polling loop ───────────────────────────────────────────────

    async def poll_forever(self, interval: float = 0.5) -> None:
        """Background task: refresh orderbook every `interval` seconds."""
        while True:
            try:
                await self.update_orderbook()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"Native orderbook poll error: {e}")
            await asyncio.sleep(interval)
