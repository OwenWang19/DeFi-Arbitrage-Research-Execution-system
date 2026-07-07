"""
aggregator_trade_executor.py - Tx/calldata builder for NativeMorphoAggregatorArb.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from eth_account import Account
from eth_account.signers.local import LocalAccount
from web3 import Web3

from config.settings import ETH_RPC_HTTP, MAX_GAS_PRICE_GWEI, PRIORITY_FEE_GWEI
from executor.callback_trade_executor import _hex_to_bytes
from optimizer.aggregator_profit_calculator import AggregatorProfitResult

logger = logging.getLogger(__name__)

AGG_GAS_LIMIT = int(os.environ.get("AGG_GAS_LIMIT", "1200000"))
AGG_PRIORITY_FEE_GWEI = float(os.environ.get("AGG_PRIORITY_FEE_GWEI", PRIORITY_FEE_GWEI))
AGG_SUPPORTS_SEPARATE_SPENDER = os.environ.get("AGG_SUPPORTS_SEPARATE_SPENDER", "0").lower() in ("1", "true", "yes")

AGGREGATOR_ARB_ABI = [
    {
        "name": "executeAggregatorArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "flashAmount", "type": "uint256"},
                    {"name": "nativeRouter", "type": "address"},
                    {"name": "nativeData", "type": "bytes"},
                    {"name": "nativeValue", "type": "uint256"},
                    {"name": "aggregatorRouter", "type": "address"},
                    {"name": "aggregatorData", "type": "bytes"},
                    {"name": "aggregatorValue", "type": "uint256"},
                    {"name": "minProfit", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "nativeWethIn", "type": "uint256"},
                    {"name": "minAggregatorWethOut", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    },
    {
        "name": "setNativeRouter",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "router", "type": "address"},
            {"name": "allowed", "type": "bool"},
        ],
        "outputs": [],
    },
]

AGGREGATOR_ARB_V2_ABI = [
    {
        "name": "executeAggregatorArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "flashAmount", "type": "uint256"},
                    {"name": "nativeRouter", "type": "address"},
                    {"name": "nativeData", "type": "bytes"},
                    {"name": "nativeValue", "type": "uint256"},
                    {"name": "aggregatorRouter", "type": "address"},
                    {"name": "aggregatorApprovalSpender", "type": "address"},
                    {"name": "aggregatorData", "type": "bytes"},
                    {"name": "aggregatorValue", "type": "uint256"},
                    {"name": "minProfit", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "nativeWethIn", "type": "uint256"},
                    {"name": "minAggregatorWethOut", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    },
]


class AggregatorTradeExecutor:
    def __init__(
        self,
        contract_addr: str,
        rpc_url: str = ETH_RPC_HTTP,
        private_key: Optional[str] = None,
    ):
        key = private_key or os.environ.get("AGG_PRIVATE_KEY", "")
        if not key:
            raise ValueError("AGG_PRIVATE_KEY is required")
        self.account: LocalAccount = Account.from_key(key)
        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        self.contract_addr = Web3.to_checksum_address(contract_addr)
        abi = AGGREGATOR_ARB_V2_ABI if AGG_SUPPORTS_SEPARATE_SPENDER else AGGREGATOR_ARB_ABI
        self.contract = self.w3.eth.contract(address=self.contract_addr, abi=abi)

    def get_gas_params(self, priority_fee_gwei: float = AGG_PRIORITY_FEE_GWEI) -> dict:
        latest = self.w3.eth.get_block("latest")
        base_fee = latest["baseFeePerGas"]
        priority_fee = Web3.to_wei(priority_fee_gwei, "gwei")
        max_fee = 2 * base_fee + priority_fee
        max_fee_gwei = max_fee / 1e9
        if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei "
                f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )
        return {
            "maxFeePerGas": max_fee,
            "maxPriorityFeePerGas": priority_fee,
        }

    @staticmethod
    def execution_params(pr: AggregatorProfitResult) -> tuple:
        fq = pr.native_firm_quote
        swap = pr.aggregator_swap
        spender = getattr(swap, "approval_spender", None) or swap.router
        if AGG_SUPPORTS_SEPARATE_SPENDER:
            return (
                pr.flash_amount_raw,
                Web3.to_checksum_address(fq.router),
                _hex_to_bytes(fq.calldata or "0x"),
                fq.value,
                Web3.to_checksum_address(swap.router),
                Web3.to_checksum_address(spender),
                _hex_to_bytes(swap.calldata or "0x"),
                swap.value,
                pr.min_profit_raw,
                fq.expiry,
                fq.amount_in_raw,
                max(0, pr.min_aggregator_weth_out_raw),
                pr.coinbase_bribe_wei,
            )
        return (
            pr.flash_amount_raw,
            Web3.to_checksum_address(fq.router),
            _hex_to_bytes(fq.calldata or "0x"),
            fq.value,
            Web3.to_checksum_address(swap.router),
            _hex_to_bytes(swap.calldata or "0x"),
            swap.value,
            pr.min_profit_raw,
            fq.expiry,
            fq.amount_in_raw,
            max(0, pr.min_aggregator_weth_out_raw),
            pr.coinbase_bribe_wei,
        )

    def build_calldata(self, pr: AggregatorProfitResult) -> str:
        return self.contract.encodeABI(fn_name="executeAggregatorArb", args=[self.execution_params(pr)])

    def build_tx(
        self,
        pr: AggregatorProfitResult,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
        gas_limit: int = AGG_GAS_LIMIT,
    ) -> dict:
        gas_params = gas_params or self.get_gas_params()
        if nonce is None:
            nonce = self.w3.eth.get_transaction_count(self.account.address, "pending")
        value = (
            pr.native_firm_quote.value
            + pr.aggregator_swap.value
            + pr.coinbase_bribe_wei
        )
        return {
            "to": self.contract_addr,
            "from": self.account.address,
            "data": self.build_calldata(pr),
            "value": value,
            "gas": gas_limit,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            **gas_params,
        }

    def build_set_native_router_tx(
        self,
        router: str,
        allowed: bool = True,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
    ) -> dict:
        gas_params = gas_params or self.get_gas_params()
        if nonce is None:
            nonce = self.w3.eth.get_transaction_count(self.account.address, "pending")
        return {
            "to": self.contract_addr,
            "from": self.account.address,
            "data": self.contract.encodeABI(
                fn_name="setNativeRouter",
                args=[Web3.to_checksum_address(router), allowed],
            ),
            "value": 0,
            "gas": 100000,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            **gas_params,
        }

    def sign_transaction(self, tx: dict) -> bytes:
        signed = self.account.sign_transaction(tx)
        return signed.rawTransaction if hasattr(signed, "rawTransaction") else signed.raw_transaction

    def eth_call(self, tx: dict) -> dict:
        call_tx = {
            "from": tx["from"],
            "to": tx["to"],
            "data": tx["data"],
            "value": tx.get("value", 0),
        }
        result = self.w3.eth.call(call_tx, "latest")
        gas_estimate = self.w3.eth.estimate_gas(call_tx)
        return {
            "ok": True,
            "return": result.hex(),
            "gas_estimate": int(gas_estimate),
            "calldata_bytes": (len(tx["data"]) - 2) // 2,
        }
