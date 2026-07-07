"""
callback_trade_executor.py - Build and submit Native/Uniswap callback arbitrage txs.

This executor targets NativeUniCallbackArb.executeCallbackArb(ExecuteParams).
It is intentionally parallel to trade_executor.py so the Aave flash-loan path
can keep running unchanged.
"""

import logging
import time
from typing import Optional

from web3 import Web3

from config.settings import (
    CALLBACK_ARBITRAGE_CONTRACT,
    CALLBACK_GAS_LIMIT,
    PRIORITY_FEE_GWEI,
    MAX_FIRM_QUOTE_AGE_MS,
    MIN_QUOTE_TTL_SECONDS,
    MAX_GAS_PRICE_GWEI,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from optimizer.callback_profit_calculator import CallbackProfitResult

logger = logging.getLogger(__name__)

MIN_SQRT_RATIO_PLUS_ONE = 4_295_128_740
MAX_SQRT_RATIO_MINUS_ONE = 1_461_446_703_485_210_103_287_273_052_203_988_822_378_723_970_341


CALLBACK_ARB_ABI = [
    {
        "name": "executeCallbackArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "pool", "type": "address"},
                    {"name": "zeroForOne", "type": "bool"},
                    {"name": "amountSpecified", "type": "int256"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                    {"name": "nativeData", "type": "bytes"},
                    {"name": "nativeRouter", "type": "address"},
                    {"name": "nativeTokenIn", "type": "address"},
                    {"name": "profitToken", "type": "address"},
                    {"name": "minProfit", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "nativeValue", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    }
]


def _hex_to_bytes(hexstr: str) -> bytes:
    h = hexstr[2:] if hexstr.startswith("0x") else hexstr
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


class CallbackTradeExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr or CALLBACK_ARBITRAGE_CONTRACT
        if not self._contract_addr:
            raise ValueError(
                "CALLBACK_ARBITRAGE_CONTRACT_ADDRESS not set in .env - deploy callback contract first"
            )
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=CALLBACK_ARB_ABI,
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
    def _execution_params(pr: CallbackProfitResult, fq: FirmQuote) -> tuple:
        sqrt_price_limit = (
            MIN_SQRT_RATIO_PLUS_ONE if pr.zero_for_one else MAX_SQRT_RATIO_MINUS_ONE
        )
        return (
            Web3.to_checksum_address(pr.pool_address),
            pr.zero_for_one,
            pr.amount_specified_raw,
            sqrt_price_limit,
            _hex_to_bytes(fq.calldata or "0x"),
            Web3.to_checksum_address(fq.router),
            Web3.to_checksum_address(pr.native_token_in),
            Web3.to_checksum_address(pr.profit_token),
            pr.min_profit_raw,
            fq.expiry,
            fq.value,
            pr.coinbase_bribe_wei,
        )

    def build_tx(
        self,
        pr: CallbackProfitResult,
        fq: FirmQuote,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
    ) -> dict:
        params = self._execution_params(pr, fq)
        calldata = self._contract.encodeABI(fn_name="executeCallbackArb", args=[params])

        gas_params = gas_params or self._fb.get_gas_params(PRIORITY_FEE_GWEI)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(self._fb.account.address, "pending")

        tx = {
            "to": Web3.to_checksum_address(self._contract_addr),
            "from": self._fb.account.address,
            "data": calldata,
            "gas": CALLBACK_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": fq.value + pr.coinbase_bribe_wei,
            **gas_params,
        }
        logger.debug(
            f"Built callback tx: dir={pr.direction} pool={pr.pool_name} "
            f"amountSpecified={pr.amount_specified_raw} minProfit={pr.min_profit_raw}"
        )
        return tx

    async def execute(self, pr: CallbackProfitResult, fq: FirmQuote) -> bool:
        logger.info(
            f"Executing callback [{pr.direction}] pool={pr.pool_name} "
            f"size={pr.size_weth:.4f}W net_profit={pr.net_profit_quote:.2f} quote"
        )

        try:
            self._validate_firm_quote_freshness(fq)
            gas_params = self._fb.get_gas_params(PRIORITY_FEE_GWEI)
            self._validate_gas_cap(gas_params)
            tx = self.build_tx(pr, fq, gas_params=gas_params)
        except Exception as e:
            logger.error(f"callback build_tx failed: {e}")
            return False

        raw_tx = self._fb.sign_transaction(tx)
        try:
            await self._fb.simulate_bundle_async([raw_tx])
        except Exception as e:
            logger.warning(f"Callback bundle simulation rejected, skipping: {e}")
            return False

        try:
            start_block = await self._fb.get_current_block_async()
            included = await self._fb.wait_for_inclusion([raw_tx], start_block)
        except Exception as e:
            logger.error(f"Callback Flashbots submission error: {e}")
            return False

        if included:
            logger.info(f"[CALLBACK SUCCESS] [{pr.direction}] net_profit={pr.net_profit_quote:.2f} quote")
        else:
            logger.warning("[CALLBACK MISS] bundle not included")
        return included
