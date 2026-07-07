"""
oneinch_client.py - Minimal 1inch v6.1 client for aggregator arbitrage.

This client is intentionally narrow for the first Native/Morpho/Aggregator
strategy: Ethereum mainnet, WETH -> USDC, and route validation that rejects any
Native-like source/address.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from config.settings import USDC_ADDRESS, WETH_ADDRESS

logger = logging.getLogger(__name__)

ONEINCH_ROUTER_V6 = "0x111111125421ca6dc452d289314280a0f8842a65"

NATIVE_BLOCKED_ADDRESSES = {
    "0xc419e67388df0c0cfad15584fc5fc7e67a234c17",
    "0x5d1a34369686ae59ac97ae4e1df5635ffda9ee7c",
    "0x8a2ddc0461fcf96f81a05529bed540d4f1eb2a00",
    "0xa540ec8c73322200d68e1b86c471a5c850854f22",
    "0xe3d41d19564922c9952f692c5dd0563030f5f2ef",
}
NATIVE_BLOCKED_LABELS = {
    "native",
    "native.org",
    "native orderflow",
    "native rfq",
    "native credit",
    "native vault",
}


@dataclass
class OneInchQuote:
    provider: str
    src: str
    dst: str
    amount_raw: int
    dst_amount_raw: int
    protocols: Any = field(default_factory=list)
    gas: int | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class OneInchSwap:
    provider: str
    src: str
    dst: str
    amount_raw: int
    dst_amount_raw: int
    router: str
    calldata: str
    value: int
    protocols: Any = field(default_factory=list)
    gas: int | None = None
    approval_spender: str | None = None
    raw: dict = field(default_factory=dict)


class OneInchClient:
    name = "1inch"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        chain_id: int = 1,
    ):
        self.api_key = api_key or os.environ.get("ONEINCH_API_KEY", "")
        self.base_url = (base_url or os.environ.get("ONEINCH_API_BASE", "https://api.1inch.dev/swap/v6.1")).rstrip("/")
        self.chain_id = chain_id
        self.protocols = os.environ.get("ONEINCH_PROTOCOLS", "").strip()
        self._session: aiohttp.ClientSession | None = None
        if not self.api_key:
            raise ValueError("ONEINCH_API_KEY is required")

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=8.0)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{self.chain_id}/{path.lstrip('/')}"

    async def get_spender(self) -> str:
        data = await self._get("approve/spender", {})
        return data.get("address", ONEINCH_ROUTER_V6)

    async def quote_exact_in(self, src: str, dst: str, amount_raw: int) -> OneInchQuote:
        params = {
            "src": src,
            "dst": dst,
            "amount": str(amount_raw),
        }
        self._add_optional_filters(params)
        data = await self._get("quote", params)
        return OneInchQuote(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(data.get("dstAmount", "0")),
            protocols=data.get("protocols", []),
            gas=int(data["gas"]) if data.get("gas") else None,
            raw=data,
        )

    async def quote_weth_to_usdc(self, weth_amount_raw: int) -> OneInchQuote:
        return await self.quote_exact_in(WETH_ADDRESS, USDC_ADDRESS, weth_amount_raw)

    async def quote_usdc_to_weth(self, usdc_amount_raw: int) -> OneInchQuote:
        return await self.quote_exact_in(USDC_ADDRESS, WETH_ADDRESS, usdc_amount_raw)

    async def swap_exact_in(
        self,
        src: str,
        dst: str,
        amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> OneInchSwap:
        params = {
            "src": src,
            "dst": dst,
            "amount": str(amount_raw),
            "from": from_address,
            "origin": from_address,
            "slippage": f"{slippage_bps / 100:.2f}",
            "disableEstimate": str(disable_estimate).lower(),
            "allowPartialFill": "false",
        }
        self._add_optional_filters(params)
        data = await self._get("swap", params)
        tx = data.get("tx", {})
        router = tx.get("to") or data.get("to") or ONEINCH_ROUTER_V6
        value = tx.get("value", "0") or "0"
        spender = data.get("spender") or data.get("allowanceTarget") or router
        return OneInchSwap(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(data.get("dstAmount", "0")),
            router=router,
            calldata=tx.get("data", "0x"),
            value=int(value, 0) if isinstance(value, str) else int(value),
            protocols=data.get("protocols", []),
            gas=int(tx["gas"]) if tx.get("gas") else None,
            approval_spender=spender,
            raw=data,
        )

    async def swap_weth_to_usdc(
        self,
        weth_amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> OneInchSwap:
        return await self.swap_exact_in(
            WETH_ADDRESS,
            USDC_ADDRESS,
            weth_amount_raw,
            from_address,
            slippage_bps=slippage_bps,
            disable_estimate=disable_estimate,
        )

    async def swap_usdc_to_weth(
        self,
        usdc_amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> OneInchSwap:
        return await self.swap_exact_in(
            USDC_ADDRESS,
            WETH_ADDRESS,
            usdc_amount_raw,
            from_address,
            slippage_bps=slippage_bps,
            disable_estimate=disable_estimate,
        )

    def _add_optional_filters(self, params: dict[str, str]) -> None:
        if self.protocols:
            params["protocols"] = self.protocols

    async def _get(self, path: str, params: dict[str, str]) -> dict:
        session = await self._get_session()
        async with session.get(self._url(path), headers=self._headers, params=params) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise ValueError(f"1inch {path} HTTP {resp.status}: {text[:500]}")
            try:
                return await resp.json(content_type=None)
            except Exception as exc:
                raise ValueError(f"1inch {path} invalid JSON: {text[:500]}") from exc


def route_contains_native(payload: Any, calldata: str = "") -> tuple[bool, list[str]]:
    """Return true if a 1inch route appears to include Native-like sources."""
    hits: list[str] = []
    lowered_data = (calldata or "").lower()
    compact_data = lowered_data[2:] if lowered_data.startswith("0x") else lowered_data
    for addr in NATIVE_BLOCKED_ADDRESSES:
        raw = addr.lower().replace("0x", "")
        if raw in compact_data:
            hits.append(f"calldata:{addr}")

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for key, value in obj.items():
                if isinstance(value, str):
                    v = value.lower()
                    if value.startswith("0x") and v in NATIVE_BLOCKED_ADDRESSES:
                        hits.append(f"{key}:{value}")
                    for label in NATIVE_BLOCKED_LABELS:
                        if label in v:
                            hits.append(f"{key}:{value}")
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(payload)
    return bool(hits), sorted(set(hits))
