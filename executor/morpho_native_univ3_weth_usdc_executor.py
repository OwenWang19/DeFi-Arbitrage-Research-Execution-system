"""
morpho_native_univ3_weth_usdc_executor.py

Calldata and tx builder for MorphoNativeUniV3WethUsdcArb.
"""

from __future__ import annotations

import time
from typing import Optional

from web3 import Web3

from config.settings import (
    MAX_FIRM_QUOTE_AGE_MS,
    MAX_GAS_PRICE_GWEI,
    MIN_QUOTE_TTL_SECONDS,
    MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT,
    MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT,
    PRIORITY_FEE_GWEI,
)
from executor.callback_trade_executor import (
    MAX_SQRT_RATIO_MINUS_ONE,
    MIN_SQRT_RATIO_PLUS_ONE,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from optimizer.morpho_native_univ3_weth_usdc_calculator import (
    DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI,
    DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI,
    MorphoNativeUniV3Result,
)

MORPHO_NATIVE_UNIV3_WETH_USDC_ABI = [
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
                    {"name": "minNativeAmountOut", "type": "uint256"},
                    {
                        "name": "uniLegs",
                        "type": "tuple[]",
                        "components": [
                            {"name": "pool", "type": "address"},
                            {"name": "zeroForOne", "type": "bool"},
                            {"name": "amountSpecified", "type": "int256"},
                            {"name": "sqrtPriceLimitX96", "type": "uint160"},
                        ],
                    },
                    {"name": "minUniAmountOut", "type": "uint256"},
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
    DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI: 0,
    DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI: 1,
}


def _hex_to_bytes(hexstr: str) -> bytes:
    h = hexstr[2:] if hexstr.startswith("0x") else hexstr
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


class MorphoNativeUniV3WethUsdcExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr or MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT
        if not self._contract_addr:
            raise ValueError("MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS not set")
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=MORPHO_NATIVE_UNIV3_WETH_USDC_ABI,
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
    def execution_params(result: MorphoNativeUniV3Result) -> tuple:
        fq = result.native_firm_quote
        uni_legs = []
        for leg in result.uni_legs:
            sqrt_price_limit = (
                MIN_SQRT_RATIO_PLUS_ONE if leg.zero_for_one else MAX_SQRT_RATIO_MINUS_ONE
            )
            uni_legs.append(
                (
                    Web3.to_checksum_address(leg.pool_address),
                    bool(leg.zero_for_one),
                    int(leg.amount_in_raw),
                    int(sqrt_price_limit),
                )
            )
        return (
            _DIR_TO_ID[result.direction],
            result.flash_amount_raw,
            Web3.to_checksum_address(fq.router),
            _hex_to_bytes(fq.calldata or "0x"),
            fq.value,
            result.min_native_amount_out_raw,
            uni_legs,
            result.min_uni_amount_out_raw,
            result.min_profit_raw,
            fq.expiry,
            result.coinbase_bribe_wei,
        )

    def encode_calldata(self, result: MorphoNativeUniV3Result) -> str:
        return self._contract.encodeABI(
            fn_name="executeArb",
            args=[self.execution_params(result)],
        )

    def build_tx(
        self,
        result: MorphoNativeUniV3Result,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
        gas_limit: Optional[int] = None,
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
            "gas": gas_limit or MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": result.native_firm_quote.value + result.coinbase_bribe_wei,
            **gas_params,
        }

    def eth_call(self, result: MorphoNativeUniV3Result, from_addr: str) -> dict:
        calldata = self.encode_calldata(result)
        call_tx = {
            "from": Web3.to_checksum_address(from_addr),
            "to": Web3.to_checksum_address(self._contract_addr),
            "data": calldata,
            "value": result.native_firm_quote.value + result.coinbase_bribe_wei,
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
