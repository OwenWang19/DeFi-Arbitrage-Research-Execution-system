"""
curve_3pool.py - Read-only Curve 3pool quoter for USDC/USDT conversion.

This module is intentionally narrow. The first Curve-router experiment only
needs stablecoin quote-token alignment between USDC and USDT, so we call the
3pool's get_dy directly instead of going through a generic router.
"""

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

import requests
from web3 import Web3

from config.settings import (
    CURVE_3POOL_ADDRESS,
    CURVE_3POOL_COINS,
    USDC_ADDRESS,
    USDC_DECIMALS,
    USDT_ADDRESS,
    USDT_DECIMALS,
)

logger = logging.getLogger(__name__)

_CURVE_3POOL_ABI = [
    {
        "name": "get_dy",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dx", "type": "uint256"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
    },
    {
        "name": "coins",
        "type": "function",
        "stateMutability": "view",
        "inputs": [{"name": "i", "type": "uint256"}],
        "outputs": [{"name": "", "type": "address"}],
    },
    {
        "name": "fee",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint256"}],
    },
]


@dataclass(frozen=True)
class CurveQuote:
    token_in: str
    token_out: str
    amount_in: float
    amount_out: float
    amount_in_raw: int
    amount_out_raw: int
    rate: float


class Curve3PoolQuoter:
    """Synchronous/asynchronous read-only wrapper around Curve 3pool get_dy."""

    def __init__(self, rpc_url: str, pool_address: str = CURVE_3POOL_ADDRESS):
        self.rpc_url = rpc_url
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 10}))
        self.pool_address = Web3.to_checksum_address(pool_address)
        self.contract = self.w3.eth.contract(address=self.pool_address, abi=_CURVE_3POOL_ABI)

    def quote(self, token_in_symbol: str, token_out_symbol: str, amount_in: float) -> Optional[CurveQuote]:
        """Return a human-readable Curve quote, or None for invalid/zero input."""
        token_in_symbol = token_in_symbol.upper()
        token_out_symbol = token_out_symbol.upper()
        if amount_in <= 0:
            return None
        if token_in_symbol == token_out_symbol:
            raw = self._to_raw(token_in_symbol, amount_in)
            return CurveQuote(
                token_in=token_in_symbol,
                token_out=token_out_symbol,
                amount_in=amount_in,
                amount_out=amount_in,
                amount_in_raw=raw,
                amount_out_raw=raw,
                rate=1.0,
            )
        if token_in_symbol not in CURVE_3POOL_COINS or token_out_symbol not in CURVE_3POOL_COINS:
            return None

        amount_in_raw = self._to_raw(token_in_symbol, amount_in)
        if amount_in_raw <= 0:
            return None

        i = CURVE_3POOL_COINS[token_in_symbol]
        j = CURVE_3POOL_COINS[token_out_symbol]
        try:
            amount_out_raw = self.contract.functions.get_dy(i, j, amount_in_raw).call()
        except Exception as exc:
            logger.warning("Curve get_dy failed %s->%s amount=%s: %s", token_in_symbol, token_out_symbol, amount_in, exc)
            return None

        amount_out = self._from_raw(token_out_symbol, amount_out_raw)
        return CurveQuote(
            token_in=token_in_symbol,
            token_out=token_out_symbol,
            amount_in=amount_in,
            amount_out=amount_out,
            amount_in_raw=amount_in_raw,
            amount_out_raw=amount_out_raw,
            rate=amount_out / amount_in if amount_in > 0 else 0.0,
        )

    async def quote_async(self, token_in_symbol: str, token_out_symbol: str, amount_in: float) -> Optional[CurveQuote]:
        return await asyncio.to_thread(self.quote, token_in_symbol, token_out_symbol, amount_in)

    def quote_many_raw(
        self,
        token_in_symbol: str,
        token_out_symbol: str,
        amount_in_raw_values: list[int],
    ) -> list[Optional[int]]:
        """Batch get_dy calls and return raw output values in input order."""
        token_in_symbol = token_in_symbol.upper()
        token_out_symbol = token_out_symbol.upper()
        if token_in_symbol == token_out_symbol:
            return list(amount_in_raw_values)
        if token_in_symbol not in CURVE_3POOL_COINS or token_out_symbol not in CURVE_3POOL_COINS:
            return [None for _ in amount_in_raw_values]

        i = CURVE_3POOL_COINS[token_in_symbol]
        j = CURVE_3POOL_COINS[token_out_symbol]
        payload = []
        for idx, amount in enumerate(amount_in_raw_values):
            data = self.contract.functions.get_dy(i, j, max(0, int(amount)))._encode_transaction_data()
            payload.append(
                {
                    "jsonrpc": "2.0",
                    "id": idx,
                    "method": "eth_call",
                    "params": [{"to": self.pool_address, "data": data}, "latest"],
                }
            )

        try:
            resp = requests.post(self.rpc_url, json=payload, timeout=10)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.warning("Curve batch get_dy failed %s->%s: %s", token_in_symbol, token_out_symbol, exc)
            return [None for _ in amount_in_raw_values]

        if isinstance(data, dict):
            data = [data]
        by_id = {int(item.get("id", -1)): item for item in data}
        out: list[Optional[int]] = []
        for idx in range(len(amount_in_raw_values)):
            item = by_id.get(idx, {})
            result = item.get("result")
            if not result or result == "0x" or item.get("error"):
                out.append(None)
            else:
                out.append(int(result, 16))
        return out

    def quote_many(self, token_in_symbol: str, token_out_symbol: str, amounts_in: list[float]) -> list[Optional[CurveQuote]]:
        raws = [self._to_raw(token_in_symbol, amount) for amount in amounts_in]
        raw_outs = self.quote_many_raw(token_in_symbol, token_out_symbol, raws)
        quotes: list[Optional[CurveQuote]] = []
        for amount, raw_in, raw_out in zip(amounts_in, raws, raw_outs):
            if raw_out is None:
                quotes.append(None)
                continue
            amount_out = self._from_raw(token_out_symbol, raw_out)
            quotes.append(
                CurveQuote(
                    token_in=token_in_symbol.upper(),
                    token_out=token_out_symbol.upper(),
                    amount_in=amount,
                    amount_out=amount_out,
                    amount_in_raw=raw_in,
                    amount_out_raw=raw_out,
                    rate=amount_out / amount if amount > 0 else 0.0,
                )
            )
        return quotes

    def verify_3pool_tokens(self) -> dict[str, str]:
        """Read token addresses for sanity checks in diagnostics."""
        return {
            "DAI": self.contract.functions.coins(0).call(),
            "USDC": self.contract.functions.coins(1).call(),
            "USDT": self.contract.functions.coins(2).call(),
        }

    @staticmethod
    def token_address(symbol: str) -> str:
        symbol = symbol.upper()
        if symbol == "USDC":
            return USDC_ADDRESS
        if symbol == "USDT":
            return USDT_ADDRESS
        raise ValueError(f"unsupported Curve token symbol: {symbol}")

    @staticmethod
    def decimals(symbol: str) -> int:
        symbol = symbol.upper()
        if symbol == "USDC":
            return USDC_DECIMALS
        if symbol == "USDT":
            return USDT_DECIMALS
        raise ValueError(f"unsupported Curve token symbol: {symbol}")

    @classmethod
    def _to_raw(cls, symbol: str, amount: float) -> int:
        return int(amount * 10 ** cls.decimals(symbol))

    @classmethod
    def _from_raw(cls, symbol: str, amount_raw: int) -> float:
        return amount_raw / 10 ** cls.decimals(symbol)
