"""
callback_router_executor.py - Calldata builder for NativeRouterCallbackArb.

This module builds transactions for the router/split callback contract. It does
not submit by itself; dry-run and future live monitors can use the same builder.
"""

import logging
from typing import Optional

from web3 import Web3

from config.settings import CALLBACK_GAS_LIMIT, PRIORITY_FEE_GWEI, MAX_GAS_PRICE_GWEI
from executor.callback_trade_executor import (
    MAX_SQRT_RATIO_MINUS_ONE,
    MIN_SQRT_RATIO_PLUS_ONE,
    _hex_to_bytes,
)
from executor.flashbots_client import FlashbotsClient
from optimizer.callback_router_profit_calculator import RouterProfitResult

logger = logging.getLogger(__name__)

ROUTER_CALLBACK_ARB_ABI = [
    {
        "name": "executeRouterCallbackArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "quoteToken", "type": "address"},
                    {
                        "name": "legs",
                        "type": "tuple[]",
                        "components": [
                            {"name": "pool", "type": "address"},
                            {"name": "zeroForOne", "type": "bool"},
                            {"name": "amountSpecified", "type": "int256"},
                            {"name": "sqrtPriceLimitX96", "type": "uint160"},
                            {"name": "nativeRouter", "type": "address"},
                            {"name": "nativeData", "type": "bytes"},
                            {"name": "nativeValue", "type": "uint256"},
                        ],
                    },
                    {"name": "minProfit", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    }
]


class CallbackRouterExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr
        if not self._contract_addr:
            raise ValueError("router callback contract address is required")
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=ROUTER_CALLBACK_ARB_ABI,
        )

    @staticmethod
    def _validate_gas_cap(gas_params: dict) -> None:
        max_fee_gwei = gas_params["maxFeePerGas"] / 1e9
        if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei "
                f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )

    @staticmethod
    def _execution_params(pr: RouterProfitResult) -> tuple:
        legs = []
        for leg in pr.legs:
            sqrt_price_limit = (
                MIN_SQRT_RATIO_PLUS_ONE if leg.zero_for_one else MAX_SQRT_RATIO_MINUS_ONE
            )
            fq = leg.firm_quote
            legs.append(
                (
                    Web3.to_checksum_address(leg.pool_address),
                    leg.zero_for_one,
                    leg.amount_specified_raw,
                    sqrt_price_limit,
                    Web3.to_checksum_address(fq.router),
                    _hex_to_bytes(fq.calldata or "0x"),
                    fq.value,
                )
            )
        return (
            Web3.to_checksum_address(pr.quote_address),
            legs,
            pr.min_profit_raw,
            pr.deadline,
            pr.coinbase_bribe_wei,
        )

    def build_calldata(self, pr: RouterProfitResult) -> str:
        params = self._execution_params(pr)
        return self._contract.encodeABI(fn_name="executeRouterCallbackArb", args=[params])

    def build_tx(
        self,
        pr: RouterProfitResult,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
        gas_limit: Optional[int] = None,
    ) -> dict:
        calldata = self.build_calldata(pr)
        gas_params = gas_params or self._fb.get_gas_params(PRIORITY_FEE_GWEI)
        self._validate_gas_cap(gas_params)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(self._fb.account.address, "pending")
        value = sum(leg.firm_quote.value for leg in pr.legs) + pr.coinbase_bribe_wei
        tx = {
            "to": Web3.to_checksum_address(self._contract_addr),
            "from": self._fb.account.address,
            "data": calldata,
            "gas": gas_limit or CALLBACK_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": value,
            **gas_params,
        }
        logger.debug(
            "Built router callback tx: legs=%d gross=%.4f net=%.4f minProfitRaw=%d",
            len(pr.legs),
            pr.gross_profit_quote,
            pr.net_profit_quote,
            pr.min_profit_raw,
        )
        return tx
