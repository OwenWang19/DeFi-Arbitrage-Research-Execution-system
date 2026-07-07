"""
okx_client.py - Narrow OKX DEX aggregator client for USDC -> WETH probing.

The OKX API can return a distinct ERC-20 approval contract and swap call
target. NativeMorphoAggregatorArb V1 only supports spender == callTarget, so
quotes with a different approval contract are marked unsupported.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import aiohttp
from yarl import URL

from config.settings import USDC_ADDRESS, WETH_ADDRESS
from feeds.oneinch_client import NATIVE_BLOCKED_ADDRESSES

logger = logging.getLogger(__name__)

OKX_ROUTER_DEFAULT = "0x5E1f62Dac767b0491e3CE72469C217365D5B48cC".lower()
OKX_APPROVAL_DEFAULT = "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f".lower()


@dataclass
class OKXQuote:
    provider: str
    src: str
    dst: str
    amount_raw: int
    dst_amount_raw: int
    protocols: Any = field(default_factory=list)
    gas: int | None = None
    router: str | None = None
    approval_spender: str | None = None
    disable_rfq: bool = False
    unsupported_reason: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class OKXSwap:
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
    disable_rfq: bool = False
    unsupported_reason: str = ""
    raw: dict = field(default_factory=dict)


class OKXClient:
    name = "okx"

    def __init__(
        self,
        api_key: str | None = None,
        secret_key: str | None = None,
        passphrase: str | None = None,
        project_id: str | None = None,
        base_url: str | None = None,
        chain_id: int = 1,
    ):
        self.api_key = api_key or os.environ.get("OKX_API_KEY", "")
        self.secret_key = secret_key or os.environ.get("OKX_SECRET_KEY", "")
        self.passphrase = passphrase or os.environ.get("OKX_PASSPHRASE", os.environ.get("OKX_API_PASSPHRASE", ""))
        self.project_id = project_id or os.environ.get("OKX_PROJECT_ID", os.environ.get("OKX_ACCESS_PROJECT", ""))
        self.base_url = (base_url or os.environ.get("OKX_API_BASE", "https://web3.okx.com")).rstrip("/")
        self.chain_id = chain_id
        self.disable_rfq = os.environ.get("OKX_DISABLE_RFQ", "false").lower() not in ("0", "false", "no")
        self.max_screen_usdc = float(os.environ.get("OKX_MAX_SCREEN_USDC", "50000"))
        default_excluded = ",".join(sorted(NATIVE_BLOCKED_ADDRESSES))
        self.exclude_pool_addresses = os.environ.get("OKX_EXCLUDE_POOL_ADDRESSES", default_excluded)
        self._manual_exclude_dex_ids = os.environ.get("OKX_EXCLUDE_DEX_IDS", "")
        self.exclude_dex_ids = self._manual_exclude_dex_ids
        self.deny_dex_name_patterns = _parse_csv(
            os.environ.get("OKX_DENY_DEX_NAME_PATTERNS", "euler")
        )
        self.auto_exclude_denied_dex_ids = os.environ.get(
            "OKX_AUTO_EXCLUDE_DENIED_DEX_IDS", "1"
        ).lower() not in ("0", "false", "no")
        self.liquidity_cache_ttl_s = float(os.environ.get("OKX_LIQUIDITY_CACHE_TTL_SECONDS", "86400"))
        self.liquidity_cache_path = Path(
            os.environ.get(
                "OKX_LIQUIDITY_CACHE_PATH",
                f"diagnostics/cache/okx_liquidity_chain{self.chain_id}.json",
            )
        )
        self._exclude_dex_ids_ready = False
        self._session: aiohttp.ClientSession | None = None
        if not self.api_key or not self.secret_key or not self.passphrase:
            raise ValueError("OKX_API_KEY, OKX_SECRET_KEY, and OKX_PASSPHRASE are required")

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=8.0)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def quote_exact_in(self, src: str, dst: str, amount_raw: int, taker: str | None = None) -> OKXQuote:
        max_raw = int(self.max_screen_usdc * 10 ** 6)
        if self.max_screen_usdc > 0 and src.lower() == USDC_ADDRESS.lower() and amount_raw > max_raw:
            return OKXQuote(
                provider=self.name,
                src=src,
                dst=dst,
                amount_raw=amount_raw,
                dst_amount_raw=0,
                unsupported_reason=f"above_okx_max_screen_usdc:{self.max_screen_usdc:g}",
            )
        await self._ensure_exclude_dex_ids()
        data = await self._get(
            "/api/v6/dex/aggregator/quote",
            self._params(src, dst, amount_raw, taker, slippage_bps=None, executable=False),
        )
        item = _first_data(data)
        router_result = item.get("routerResult", item)
        return self._quote_from_response(src, dst, amount_raw, router_result, item)

    async def quote_usdc_to_weth(self, usdc_amount_raw: int, taker: str | None = None) -> OKXQuote:
        return await self.quote_exact_in(USDC_ADDRESS, WETH_ADDRESS, usdc_amount_raw, taker=taker)

    async def swap_exact_in(
        self,
        src: str,
        dst: str,
        amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> OKXSwap:
        await self._ensure_exclude_dex_ids()
        data = await self._get(
            "/api/v6/dex/aggregator/swap",
            self._params(src, dst, amount_raw, from_address, slippage_bps=slippage_bps, executable=True),
        )
        item = _first_data(data)
        router_result = item.get("routerResult", item)
        return self._swap_from_response(src, dst, amount_raw, router_result, item)

    async def swap_usdc_to_weth(
        self,
        usdc_amount_raw: int,
        from_address: str,
        slippage_bps: int = 50,
        disable_estimate: bool = True,
    ) -> OKXSwap:
        return await self.swap_exact_in(
            USDC_ADDRESS,
            WETH_ADDRESS,
            usdc_amount_raw,
            from_address,
            slippage_bps=slippage_bps,
            disable_estimate=disable_estimate,
        )

    def _params(
        self,
        src: str,
        dst: str,
        amount_raw: int,
        taker: str | None,
        slippage_bps: int | None,
        executable: bool,
    ) -> dict[str, str]:
        params = {
            "chainIndex": str(self.chain_id),
            "amount": str(amount_raw),
            "swapMode": "exactIn",
            "fromTokenAddress": src,
            "toTokenAddress": dst,
        }
        if taker:
            params["userWalletAddress"] = taker
        if slippage_bps is not None:
            params["slippagePercent"] = f"{slippage_bps / 100:.4f}".rstrip("0").rstrip(".")
        if executable:
            params["approveTransaction"] = "true"
            params["approveAmount"] = str(amount_raw)
        if self.disable_rfq:
            params["disableRFQ"] = "true"
        if self.exclude_pool_addresses:
            params["excludePoolAddresses"] = self.exclude_pool_addresses
        if self.exclude_dex_ids:
            params["excludeDexIds"] = self.exclude_dex_ids
        return params

    async def _ensure_exclude_dex_ids(self) -> None:
        if self._exclude_dex_ids_ready:
            return
        self._exclude_dex_ids_ready = True
        if not self.auto_exclude_denied_dex_ids or not self.deny_dex_name_patterns:
            self.exclude_dex_ids = _join_unique_csv(self._manual_exclude_dex_ids)
            return
        try:
            liquidity = await self.get_liquidity_sources()
            denied_ids, denied_names = _match_liquidity_dex_ids(
                liquidity,
                self.deny_dex_name_patterns,
            )
        except Exception as exc:
            self.exclude_dex_ids = _join_unique_csv(self._manual_exclude_dex_ids)
            logger.warning("OKX denied-dex auto discovery failed; using manual excludeDexIds only: %s", exc)
            return
        self.exclude_dex_ids = _join_unique_csv(self._manual_exclude_dex_ids, ",".join(denied_ids))
        if denied_ids:
            logger.info(
                "OKX auto excludeDexIds matched denied venues ids=%s names=%s",
                ",".join(denied_ids),
                ",".join(denied_names[:8]),
            )

    async def get_liquidity_sources(self, *, force_refresh: bool = False) -> list[dict]:
        cached = None if force_refresh else self._read_liquidity_cache()
        if cached is not None:
            return cached
        data = await self._get(
            "/api/v6/dex/aggregator/get-liquidity",
            {"chainIndex": str(self.chain_id)},
        )
        sources = data.get("data") or []
        if not isinstance(sources, list):
            raise ValueError(f"OKX get-liquidity unexpected data: {str(data)[:300]}")
        self._write_liquidity_cache(sources)
        return sources

    def _read_liquidity_cache(self) -> list[dict] | None:
        try:
            if self.liquidity_cache_ttl_s <= 0 or not self.liquidity_cache_path.exists():
                return None
            payload = json.loads(self.liquidity_cache_path.read_text())
            ts = float(payload.get("fetched_at", 0))
            if time.time() - ts > self.liquidity_cache_ttl_s:
                return None
            data = payload.get("data")
            return data if isinstance(data, list) else None
        except Exception:
            return None

    def _write_liquidity_cache(self, sources: list[dict]) -> None:
        try:
            self.liquidity_cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "chain_id": self.chain_id,
                "fetched_at": time.time(),
                "data": sources,
            }
            self.liquidity_cache_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        except Exception as exc:
            logger.debug("OKX liquidity cache write skipped: %s", exc)

    async def _get(self, path: str, params: dict[str, str]) -> dict:
        query = urlencode(params)
        request_path = f"{path}?{query}" if query else path
        headers = self._headers("GET", request_path, "")
        session = await self._get_session()
        async with session.get(URL(f"{self.base_url}{request_path}", encoded=True), headers=headers) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise ValueError(f"OKX {path} HTTP {resp.status}: {text[:500]}")
            try:
                data = await resp.json(content_type=None)
            except Exception as exc:
                raise ValueError(f"OKX {path} invalid JSON: {text[:500]}") from exc
        if str(data.get("code", "0")) != "0":
            raise ValueError(f"OKX {path} code={data.get('code')} msg={data.get('msg')} data={str(data)[:500]}")
        return data

    def _headers(self, method: str, request_path: str, body: str) -> dict[str, str]:
        timestamp = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        prehash = f"{timestamp}{method.upper()}{request_path}{body}"
        digest = hmac.new(
            self.secret_key.encode("utf-8"),
            prehash.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        headers = {
            "OK-ACCESS-KEY": self.api_key,
            "OK-ACCESS-SIGN": base64.b64encode(digest).decode("ascii"),
            "OK-ACCESS-TIMESTAMP": timestamp,
            "OK-ACCESS-PASSPHRASE": self.passphrase,
            "Content-Type": "application/json",
        }
        if self.project_id:
            headers["OK-ACCESS-PROJECT"] = self.project_id
        return headers

    def _quote_from_response(self, src: str, dst: str, amount_raw: int, router_result: dict, item: dict) -> OKXQuote:
        tx = item.get("tx", {}) or {}
        router = tx.get("to")
        spender = _approval_spender(item) or router
        return OKXQuote(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(router_result.get("toTokenAmount", "0")),
            protocols=router_result.get("dexRouterList", []),
            gas=_int_or_none(router_result.get("estimateGasFee") or tx.get("gas")),
            router=router,
            approval_spender=spender,
            disable_rfq=self.disable_rfq,
            unsupported_reason="",
            raw=item,
        )

    def _swap_from_response(self, src: str, dst: str, amount_raw: int, router_result: dict, item: dict) -> OKXSwap:
        tx = item.get("tx", {}) or {}
        router = tx.get("to") or OKX_ROUTER_DEFAULT
        spender = _approval_spender(item) or router
        unsupported = ""
        if spender and router and spender.lower() != router.lower():
            unsupported = f"spender_differs_from_call_target:{spender}"
        return OKXSwap(
            provider=self.name,
            src=src,
            dst=dst,
            amount_raw=amount_raw,
            dst_amount_raw=int(router_result.get("toTokenAmount", "0")),
            router=router,
            calldata=tx.get("data", "0x") or "0x",
            value=_int_or_zero(tx.get("value")),
            protocols=router_result.get("dexRouterList", []),
            gas=_int_or_none(tx.get("gas") or router_result.get("estimateGasFee")),
            approval_spender=spender,
            disable_rfq=self.disable_rfq,
            unsupported_reason=unsupported,
            raw=item,
        )


class OKXProjectPoolClient:
    """Round-robin OKX clients across project-level quota lanes.

    OKX rate limits are project-scoped in practice for this workload. This
    wrapper keeps the provider interface identical to OKXClient while spreading
    consecutive quote/swap calls across one active key per project.
    """

    name = "okx_project_pool"

    def __init__(
        self,
        lanes: list[tuple[str, OKXClient]],
        *,
        retry_on_rate_limit: bool = True,
    ):
        if not lanes:
            raise ValueError("OKXProjectPoolClient requires at least one lane")
        self.lanes = lanes
        self.retry_on_rate_limit = retry_on_rate_limit
        self._idx = 0
        self._lock = asyncio.Lock()
        lane_names = ",".join(label for label, _ in lanes)
        logger.info("OKX project pool enabled lanes=%s clients=%d", lane_names, len(lanes))

    async def close(self) -> None:
        for _, client in self.lanes:
            await client.close()

    async def quote_exact_in(self, *args, **kwargs) -> OKXQuote:
        return await self._call_with_rotation("quote_exact_in", *args, **kwargs)

    async def swap_exact_in(self, *args, **kwargs) -> OKXSwap:
        return await self._call_with_rotation("swap_exact_in", *args, **kwargs)

    async def quote_usdc_to_weth(self, *args, **kwargs) -> OKXQuote:
        return await self._call_with_rotation("quote_usdc_to_weth", *args, **kwargs)

    async def swap_usdc_to_weth(self, *args, **kwargs) -> OKXSwap:
        return await self._call_with_rotation("swap_usdc_to_weth", *args, **kwargs)

    async def _next_lane(self) -> tuple[str, OKXClient]:
        async with self._lock:
            lane = self.lanes[self._idx % len(self.lanes)]
            self._idx += 1
            return lane

    async def _call_with_rotation(self, method_name: str, *args, **kwargs):
        attempts = len(self.lanes) if self.retry_on_rate_limit else 1
        errors: list[str] = []
        for _ in range(max(1, attempts)):
            label, client = await self._next_lane()
            try:
                result = await getattr(client, method_name)(*args, **kwargs)
                if hasattr(result, "provider"):
                    result.provider = f"okx:{label}"
                return result
            except Exception as exc:
                text = str(exc)
                if not _is_okx_rate_limit(exc):
                    raise
                errors.append(f"{label}:{_short_error_text(text)}")
                logger.warning("OKX project lane rate-limited lane=%s method=%s", label, method_name)
                continue
        raise ValueError(f"OKX project pool exhausted by rate limits: {';'.join(errors)}")


def build_okx_provider_from_env(chain_id: int = 1) -> OKXClient | OKXProjectPoolClient:
    """Build a single OKX client or a project-lane pool from environment.

    Env shape for project-first mode:
      OKX_KEY_POOL_MODE=project_first
      OKX_PROJECT_LANES=p1,p2,p3
      OKX_P1_ACTIVE_KEY_PREFIX=OKX_P1_K1
      OKX_P1_K1_API_KEY=...
      OKX_P1_K1_SECRET_KEY=...
      OKX_P1_K1_PASSPHRASE=...

    The same pattern applies to P2/P3. Values are intentionally never logged.
    """

    mode = os.environ.get("OKX_KEY_POOL_MODE", "").strip().lower()
    if mode not in ("project_first", "project_pool", "pool"):
        return OKXClient(chain_id=chain_id)

    lane_ids = _parse_csv(os.environ.get("OKX_PROJECT_LANES", "p1,p2,p3"))
    base_url = os.environ.get("OKX_API_BASE", "https://web3.okx.com")
    shared_passphrase = os.environ.get("OKX_PASSPHRASE", os.environ.get("OKX_API_PASSPHRASE", ""))
    lanes: list[tuple[str, OKXClient]] = []
    missing: list[str] = []

    for lane_id in lane_ids:
        lane_env = lane_id.upper().replace("-", "_")
        default_prefix = f"OKX_{lane_env}_K1"
        prefix = os.environ.get(f"OKX_{lane_env}_ACTIVE_KEY_PREFIX", default_prefix)
        api_key = os.environ.get(f"{prefix}_API_KEY", "")
        secret_key = os.environ.get(f"{prefix}_SECRET_KEY", "")
        passphrase = os.environ.get(f"{prefix}_PASSPHRASE", shared_passphrase)
        project_id = os.environ.get(f"{prefix}_PROJECT_ID", os.environ.get(f"OKX_{lane_env}_PROJECT_ID", ""))
        label = os.environ.get(f"OKX_{lane_env}_LABEL", lane_id)
        if not api_key or not secret_key or not passphrase:
            missing.append(lane_id)
            continue
        lanes.append(
            (
                label,
                OKXClient(
                    api_key=api_key,
                    secret_key=secret_key,
                    passphrase=passphrase,
                    project_id=project_id,
                    base_url=base_url,
                    chain_id=chain_id,
                ),
            )
        )

    if not lanes:
        raise ValueError(f"OKX_KEY_POOL_MODE={mode} but no complete lanes configured; missing={','.join(missing)}")
    if missing:
        logger.warning("OKX project pool skipped incomplete lanes=%s", ",".join(missing))
    return OKXProjectPoolClient(lanes)


def _first_data(payload: dict) -> dict:
    data = payload.get("data", [])
    if not data:
        raise ValueError(f"OKX empty data: {json.dumps(payload)[:500]}")
    return data[0]


def _approval_spender(item: dict) -> str | None:
    signature_data = item.get("signatureData", []) or []
    for entry in signature_data:
        if isinstance(entry, str):
            try:
                entry = json.loads(entry)
            except Exception:
                continue
        if isinstance(entry, dict):
            approve_contract = entry.get("approveContract") or entry.get("approveAddress")
            if approve_contract:
                return approve_contract
    return item.get("approveContract") or item.get("approveAddress") or OKX_APPROVAL_DEFAULT


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value, 0) if isinstance(value, str) else int(value)


def _int_or_zero(value: Any) -> int:
    parsed = _int_or_none(value)
    return parsed if parsed is not None else 0


def _parse_csv(value: str) -> list[str]:
    out: list[str] = []
    for raw in (value or "").split(","):
        item = raw.strip()
        if item:
            out.append(item)
    return out


def _normalize_name(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch.isalnum())


def _join_unique_csv(*values: str) -> str:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        for raw in (value or "").split(","):
            item = raw.strip()
            if not item or item in seen:
                continue
            seen.add(item)
            out.append(item)
    return ",".join(out)


def _match_liquidity_dex_ids(sources: list[dict], patterns: list[str]) -> tuple[list[str], list[str]]:
    normalized_patterns = [_normalize_name(p) for p in patterns if _normalize_name(p)]
    ids: list[str] = []
    names: list[str] = []
    seen: set[str] = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        name = str(source.get("name") or "")
        dex_id = str(source.get("id") or "").strip()
        normalized_name = _normalize_name(name)
        if not dex_id or not normalized_name:
            continue
        if any(pattern in normalized_name for pattern in normalized_patterns):
            if dex_id not in seen:
                seen.add(dex_id)
                ids.append(dex_id)
                names.append(name)
    return ids, names


def _is_okx_rate_limit(exc: Exception) -> bool:
    text = str(exc).lower()
    return "429" in text or "50011" in text or "too many requests" in text


def _short_error_text(text: str, limit: int = 160) -> str:
    return " ".join(text.split())[:limit]
