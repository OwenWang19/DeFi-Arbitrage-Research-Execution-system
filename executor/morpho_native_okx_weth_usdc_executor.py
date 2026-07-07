"""
morpho_native_okx_weth_usdc_executor.py

Calldata/tx builder for MorphoNativeOkxWethUsdcArb.
"""

from __future__ import annotations

import time
from typing import Optional

from web3 import Web3

from config.settings import (
    MAX_FIRM_QUOTE_AGE_MS,
    MAX_GAS_PRICE_GWEI,
    MIN_QUOTE_TTL_SECONDS,
    MORPHO_NATIVE_OKX_GAS_LIMIT,
    MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT,
    PRIORITY_FEE_GWEI,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from feeds.okx_client import OKXSwap
from optimizer.morpho_native_okx_weth_usdc_calculator import (
    DIR_BORROW_USDC_BUY_NATIVE_SELL_OKX,
    DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX,
    MorphoNativeOkxResult,
)

MORPHO_NATIVE_OKX_WETH_USDC_ABI = [
    {
        "name": "executeArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "direction", "type": "uint8"},
                    {"name": "flashAmount", "type": "uint256"},
                    {"name": "nativeRouter", "type": "address"},
                    {"name": "nativeData", "type": "bytes"},
                    {"name": "nativeValue", "type": "uint256"},
                    {"name": "okxRouter", "type": "address"},
                    {"name": "okxApprovalSpender", "type": "address"},
                    {"name": "okxData", "type": "bytes"},
                    {"name": "okxValue", "type": "uint256"},
                    {"name": "minOkxAmountOut", "type": "uint256"},
                    {"name": "minProfit", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    }
]

_DIR_TO_ID = {
    DIR_BORROW_WETH_SELL_NATIVE_BUY_OKX: 0,
    DIR_BORROW_USDC_BUY_NATIVE_SELL_OKX: 1,
}


def _hex_to_bytes(hexstr: str) -> bytes:
    h = hexstr[2:] if hexstr.startswith("0x") else hexstr
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


class MorphoNativeOkxWethUsdcExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr or MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT
        if not self._contract_addr:
            raise ValueError("MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT_ADDRESS not set")
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=MORPHO_NATIVE_OKX_WETH_USDC_ABI,
        )

    @staticmethod
    def _validate_firm_quote_freshness(fq: FirmQuote) -> None:
        now = time.time()
        age_ms = (now - fq.fetched_at) * 1000
        ttl_seconds = fq.expiry - int(now) if fq.expiry > 0 else 0
        if age_ms > MAX_FIRM_QUOTE_AGE_MS:
            raise ValueError(f"firm quote too old: age={age_ms:.0f}ms")
        if fq.expiry > 0 and int(now) >= fq.expiry:
            raise ValueError("firm quote expired")
        if fq.expiry > 0 and ttl_seconds < MIN_QUOTE_TTL_SECONDS:
            raise ValueError(f"firm quote TTL too short: ttl={ttl_seconds}s")

    @staticmethod
    def _validate_gas_cap(gas_params: dict) -> None:
        max_fee_gwei = gas_params["maxFeePerGas"] / 1e9
        if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei "
                f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )

    @staticmethod
    def execution_params(result: MorphoNativeOkxResult) -> tuple:
        fq = result.native_firm_quote
        okx = result.okx_swap
        return (
            _DIR_TO_ID[result.direction],
            result.flash_amount_raw,
            Web3.to_checksum_address(fq.router),
            _hex_to_bytes(fq.calldata or "0x"),
            fq.value,
            Web3.to_checksum_address(okx.router),
            Web3.to_checksum_address(okx.approval_spender or okx.router),
            _hex_to_bytes(okx.calldata or "0x"),
            okx.value,
            result.min_okx_amount_out_raw,
            result.min_profit_raw,
            fq.expiry,
            result.coinbase_bribe_wei,
        )

    def encode_calldata(self, result: MorphoNativeOkxResult) -> str:
        return self._contract.encodeABI(
            fn_name="executeArb",
            args=[self.execution_params(result)],
        )

    def build_tx(
        self,
        result: MorphoNativeOkxResult,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
    ) -> dict:
        self._validate_firm_quote_freshness(result.native_firm_quote)
        calldata = self.encode_calldata(result)
        gas_params = gas_params or self._fb.get_gas_params(PRIORITY_FEE_GWEI)
        self._validate_gas_cap(gas_params)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(self._fb.account.address, "pending")
        return {
            "to": Web3.to_checksum_address(self._contract_addr),
            "from": self._fb.account.address,
            "data": calldata,
            "gas": MORPHO_NATIVE_OKX_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": (
                result.native_firm_quote.value
                + result.okx_swap.value
                + result.coinbase_bribe_wei
            ),
            **gas_params,
        }

    def eth_call(self, result: MorphoNativeOkxResult, from_addr: str) -> dict:
        calldata = self.encode_calldata(result)
        call_tx = {
            "from": Web3.to_checksum_address(from_addr),
            "to": Web3.to_checksum_address(self._contract_addr),
            "data": calldata,
            "value": (
                result.native_firm_quote.value
                + result.okx_swap.value
                + result.coinbase_bribe_wei
            ),
        }
        started = time.time()
        ret = self._fb.w3.eth.call(call_tx, "latest")
        elapsed_ms = (time.time() - started) * 1000
        gas_estimate = None
        try:
            gas_estimate = self._fb.w3.eth.estimate_gas(call_tx)
        except Exception:
            pass
        return {
            "ok": True,
            "return": ret.hex(),
            "elapsed_ms": elapsed_ms,
            "gas_estimate": gas_estimate,
            "calldata_bytes": (len(calldata) - 2) // 2,
        }
