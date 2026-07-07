"""
Small bloXroute Cloud-API client for bundle experiments.

This module is intentionally not wired into callback_monitor.py. Use
bloxroute_bundle_experiment.py to test bloXroute separately from the live bot.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass
from typing import Any

import requests
from requests import HTTPError


_REQUEST_IDS = itertools.count(1)


@dataclass(frozen=True)
class BloxrouteConfig:
    api_url: str = "https://api.blxrbdn.com"
    tools_url: str = "https://tools.bloxroute.com"
    authorization: str = ""
    timeout_seconds: float = 2.5
    blockchain_network: str = "Mainnet"


class BloxrouteBundleClient:
    """HTTP JSON-RPC wrapper for bloXroute ETH bundle APIs."""

    def __init__(self, config: BloxrouteConfig):
        if not config.authorization:
            raise ValueError(
                "Missing bloXroute authorization header. Set BLOXROUTE_AUTH_HEADER."
            )
        self.config = config
        self.session = requests.Session()

    def simulate_bundle(
        self,
        raw_txs: list[str],
        target_block: int,
        state_block_number: str = "latest",
        timestamp: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "transaction": _normalize_raw_txs(raw_txs),
            "block_number": hex(target_block),
            "state_block_number": state_block_number,
            "blockchain_network": self.config.blockchain_network,
        }
        if timestamp is not None:
            params["timestamp"] = timestamp
        return self._call("blxr_simulate_bundle", params)

    def submit_bundle(
        self,
        raw_txs: list[str],
        target_block: int,
        mev_builders: dict[str, str] | None = None,
        min_timestamp: int | None = None,
        max_timestamp: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "transaction": _normalize_raw_txs(raw_txs),
            "block_number": hex(target_block),
            "blockchain_network": self.config.blockchain_network,
        }
        if mev_builders:
            params["mev_builders"] = mev_builders
        if min_timestamp is not None:
            params["min_timestamp"] = min_timestamp
        if max_timestamp is not None:
            params["max_timestamp"] = max_timestamp
        return self._call("blxr_submit_bundle", params)

    def get_eth_bundle_trace(
        self,
        bundle_hash: str,
        block_number: int | None = None,
    ) -> dict[str, Any]:
        if not bundle_hash:
            raise ValueError("bundle_hash is required")
        params: dict[str, Any] = {}
        if block_number is not None:
            params["block_number"] = str(block_number)
        headers = {
            "Content-Type": "application/json",
            "Authorization": self.config.authorization,
        }
        started = time.perf_counter()
        response = self.session.get(
            f"{self.config.tools_url.rstrip('/')}/ethbundletrace/{bundle_hash}",
            headers=headers,
            params=params,
            timeout=max(self.config.timeout_seconds, 5.0),
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            response.raise_for_status()
        except HTTPError as exc:
            body = response.text[:1000]
            raise RuntimeError(
                f"bloXroute bundle trace HTTP {response.status_code}: {body}"
            ) from exc
        data = response.json()
        data["_elapsed_ms"] = elapsed_ms
        return data

    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": str(next(_REQUEST_IDS)),
            "method": method,
            "params": params,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": self.config.authorization,
        }
        started = time.perf_counter()
        response = self.session.post(
            self.config.api_url,
            json=payload,
            headers=headers,
            timeout=self.config.timeout_seconds,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            response.raise_for_status()
        except HTTPError as exc:
            body = response.text[:1000]
            raise RuntimeError(
                f"bloXroute HTTP {response.status_code}: {body}"
            ) from exc
        data = response.json()
        data["_elapsed_ms"] = elapsed_ms
        if "error" in data:
            raise RuntimeError(data["error"])
        return data


def make_mev_builders(builders: str | None) -> dict[str, str] | None:
    """
    Convert a comma-separated builder list to bloXroute's mev_builders object.

    bloXroute requires a signature value for each builder; an empty string is
    allowed by their docs for non-Flashbots-style builder routing.
    """
    if not builders:
        return None
    names = [name.strip() for name in builders.split(",") if name.strip()]
    if not names:
        return None
    return {name: "" for name in names}


def _normalize_raw_txs(raw_txs: list[str]) -> list[str]:
    cleaned: list[str] = []
    for tx in raw_txs:
        value = tx.strip()
        if value.startswith("0x"):
            value = value[2:]
        if not value:
            raise ValueError("Empty raw transaction")
        cleaned.append(value)
    return cleaned
