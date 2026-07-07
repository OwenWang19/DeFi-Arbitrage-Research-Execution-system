"""
zerox_client.py - Narrow 0x Swap API client for USDC -> WETH probing.

0x v2 AllowanceHolder responses can use a different approval spender from the
transaction call target. The current NativeMorphoAggregatorArb approves the
call target only, so this client marks such quotes as unsupported for the V1
contract instead of trying to execute them.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from config.settings import USDC_ADDRESS, WETH_ADDRESS

logger = logging.getLogger(__name__)


@dataclass
class ZeroXQuote:
    provider: str
    src: str
    dst: str
    amount_raw: int
    dst_amount_raw: int
    protocols: Any = field(default_factory=list)
    gas: int | None = None
    router: str | None = None
    approval_spender: str | None = None
    unsupported_reason: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class ZeroXSwap:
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
    unsupported_reason: str = ""
    raw: dict = field(default_factory=dict)


class ZeroXClient:
    name = "0x"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        chain_id: int = 1,
    ):
        self.api_key = api_key or os.environ.get("ZEROX_API_KEY", "")
        self.base_url = (base_url or os.environ.get("ZEROX_API_BASE", "https://api.0x.org")).rstrip("/")
        self.chain_id = chain_id
        self.excluded_sources = os.environ.get("ZEROX_EXCLUDED_SOURCES", "").strip()
        self._session: aiohttp.ClientSession | None = None
        if not self.api_key:
            raise ValueError("ZEROX_API_KEY is required for 0x provider")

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
        return {
            "0x-api-key": self.api_key,
            "0x-version": "v2",
        }

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    async def quote_exact_in(self, src: str, dst: str, amount_raw: int, taker: str | None = None) -> ZeroXQuote:
        data = await self._get(
            "swap/allowance-holder/price",
            self._params(src, dst, amount_raw, taker),
        )
        return self._quote_from_response(src, dst, amount_raw, data)

    async def quote_usdc_to_weth(self, usdc_amount_raw: int, taker: str | None = None) -> ZeroXQuote:
        return await self.quote_exact_in(USDC_ADDRESS, WETH_ADDRESS, usdc_amount_raw, taker=taker)

    async def swap_exact_in(
        self,
        src: str,
        dst: str,
        amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> ZeroXSwap:
        params = self._params(src, dst, amount_raw, from_address)
        params["slippageBps"] = str(slippage_bps)
        data = await self._get("swap/allowance-holder/quote", params)
        return self._swap_from_response(src, dst, amount_raw, data)

    async def swap_usdc_to_weth(
        self,
        usdc_amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> ZeroXSwap:
        return await self.swap_exact_in(
            USDC_ADDRESS,
            WETH_ADDRESS,
            usdc_amount_raw,
            from_address,
            slippage_bps=slippage_bps,
            disable_estimate=disable_estimate,
        )

    def _params(self, src: str, dst: str, amount_raw: int, taker: str | None) -> dict[str, str]:
        params = {
            "chainId": str(self.chain_id),
            "sellToken": src,
            "buyToken": dst,
            "sellAmount": str(amount_raw),
        }
        if taker:
            params["taker"] = taker
        if self.excluded_sources:
            params["excludedSources"] = self.excluded_sources
        return params

    async def _get(self, path: str, params: dict[str, str]) -> dict:
        session = await self._get_session()
        async with session.get(self._url(path), headers=self._headers, params=params) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise ValueError(f"0x {path} HTTP {resp.status}: {text[:500]}")
            try:
                return await resp.json(content_type=None)
            except Exception as exc:
                raise ValueError(f"0x {path} invalid JSON: {text[:500]}") from exc

    def _quote_from_response(self, src: str, dst: str, amount_raw: int, data: dict) -> ZeroXQuote:
        router = _tx_to(data)
        spender = _approval_spender(data) or router
        # The indicative /price response often has no transaction.to. That is
        # fine for screening; the executable /quote response is checked later.
        unsupported = ""
        return ZeroXQuote(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(data.get("buyAmount", "0")),
            protocols=data.get("route", {}),
            gas=_int_or_none(data.get("gas")),
            router=router,
            approval_spender=spender,
            unsupported_reason=unsupported,
            raw=data,
        )

    def _swap_from_response(self, src: str, dst: str, amount_raw: int, data: dict) -> ZeroXSwap:
        tx = data.get("transaction", {}) or {}
        router = _tx_to(data)
        spender = _approval_spender(data) or router
        value = tx.get("value", data.get("value", "0")) or "0"
        unsupported = _unsupported_reason(router, spender)
        return ZeroXSwap(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(data.get("buyAmount", "0")),
            router=router or "",
            calldata=tx.get("data", data.get("data", "0x")) or "0x",
            value=int(value, 0) if isinstance(value, str) else int(value),
            protocols=data.get("route", {}),
            gas=_int_or_none(tx.get("gas") or data.get("gas")),
            approval_spender=spender,
            unsupported_reason=unsupported,
            raw=data,
        )


def _tx_to(data: dict) -> str | None:
    tx = data.get("transaction", {}) or {}
    return tx.get("to") or data.get("to")


def _approval_spender(data: dict) -> str | None:
    issues = data.get("issues", {}) or {}
    allowance = issues.get("allowance", {}) or {}
    return (
        allowance.get("spender")
        or data.get("allowanceTarget")
        or data.get("approvalSpender")
    )


def _unsupported_reason(router: str | None, spender: str | None) -> str:
    if not router:
        return "missing_call_target"
    if spender and spender.lower() != router.lower():
        return f"spender_differs_from_call_target:{spender}"
    return ""


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value, 0) if isinstance(value, str) else int(value)
