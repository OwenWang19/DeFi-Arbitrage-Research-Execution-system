"""
callback_curve_router_executor.py - Calldata builder for NativeCurveRouterCallbackArb.

This builder mirrors the live router executor, but adds a Curve 3pool leg that
converts the newly received opposite quote token back into the selected final
quote token before the contract checks profit.
"""

import logging
from typing import Optional

from web3 import Web3

from config.settings import (
    CALLBACK_GAS_LIMIT,
    CURVE_3POOL_ADDRESS,
    CURVE_3POOL_COINS,
    MAX_GAS_PRICE_GWEI,
    PRIORITY_FEE_GWEI,
    SLIPPAGE_BPS,
    USDC_ADDRESS,
    USDT_ADDRESS,
)
from executor.callback_trade_executor import (
    MAX_SQRT_RATIO_MINUS_ONE,
    MIN_SQRT_RATIO_PLUS_ONE,
    _hex_to_bytes,
)
from executor.flashbots_client import FlashbotsClient
from optimizer.callback_curve_router_profit_calculator import CurveRouterProfitResult

logger = logging.getLogger(__name__)

CURVE_ROUTER_CALLBACK_ARB_ABI = [
    {
        "name": "executeCurveRouterCallbackArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "finalQuoteToken", "type": "address"},
                    {"name": "oppositeQuoteToken", "type": "address"},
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
                    {
                        "name": "curve",
                        "type": "tuple",
                        "components": [
                            {"name": "pool", "type": "address"},
                            {"name": "tokenIn", "type": "address"},
                            {"name": "tokenOut", "type": "address"},
                            {"name": "i", "type": "int128"},
                            {"name": "j", "type": "int128"},
                            {"name": "minDy", "type": "uint256"},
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


def _token_address(symbol: str) -> str:
    symbol = symbol.upper()
    if symbol == "USDC":
        return USDC_ADDRESS
    if symbol == "USDT":
        return USDT_ADDRESS
    raise ValueError(f"unsupported Curve router quote token: {symbol}")


class CallbackCurveRouterExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
        curve_slippage_bps: int = SLIPPAGE_BPS,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr
        self._curve_slippage_bps = int(curve_slippage_bps)
        if not self._contract_addr:
            raise ValueError("curve router callback contract address is required")
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=CURVE_ROUTER_CALLBACK_ARB_ABI,
        )

    @staticmethod
    def _validate_gas_cap(gas_params: dict) -> None:
        max_fee_gwei = gas_params["maxFeePerGas"] / 1e9
        if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei "
                f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )

    def _curve_params(self, pr: CurveRouterProfitResult) -> tuple:
        token_in = _token_address(pr.opposite_quote_symbol)
        token_out = _token_address(pr.final_quote_symbol)
        i = CURVE_3POOL_COINS[pr.opposite_quote_symbol]
        j = CURVE_3POOL_COINS[pr.final_quote_symbol]
        min_dy = 0
        if pr.curve_quote and pr.curve_quote.amount_out_raw > 0:
            min_dy = int(
                pr.curve_quote.amount_out_raw
                * max(0, 10_000 - self._curve_slippage_bps)
                / 10_000
            )
        return (
            Web3.to_checksum_address(CURVE_3POOL_ADDRESS),
            Web3.to_checksum_address(token_in),
            Web3.to_checksum_address(token_out),
            int(i),
            int(j),
            min_dy,
        )

    def _execution_params(self, pr: CurveRouterProfitResult) -> tuple:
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
            Web3.to_checksum_address(pr.final_quote_address),
            Web3.to_checksum_address(_token_address(pr.opposite_quote_symbol)),
            legs,
            self._curve_params(pr),
            pr.min_profit_raw,
            pr.deadline,
            pr.coinbase_bribe_wei,
        )

    def build_calldata(self, pr: CurveRouterProfitResult) -> str:
        params = self._execution_params(pr)
        return self._contract.encodeABI(fn_name="executeCurveRouterCallbackArb", args=[params])

    def build_tx(
        self,
        pr: CurveRouterProfitResult,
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
            "Built curve router callback tx: legs=%d gross=%.4f net=%.4f minProfitRaw=%d",
            len(pr.legs),
            pr.gross_profit_quote,
            pr.net_profit_quote,
            pr.min_profit_raw,
        )
        return tx
