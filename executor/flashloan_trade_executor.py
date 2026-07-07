"""
flashloan_trade_executor.py - Build and submit generic Aave flash-loan arb txs.

Targets NativeUniFlashLoanArb.executeFlashLoanArb(ExecuteParams). This is
separate from callback_trade_executor.py and the legacy WETH/USDT-only
trade_executor.py.
"""

import logging
import time
from typing import Optional

from web3 import Web3

from config.settings import (
    FLASHLOAN_ARBITRAGE_CONTRACT,
    FLASHLOAN_GAS_LIMIT,
    MAX_FIRM_QUOTE_AGE_MS,
    MAX_GAS_PRICE_GWEI,
    MIN_QUOTE_TTL_SECONDS,
    PRIORITY_FEE_GWEI,
    SLIPPAGE_BPS,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from optimizer.flashloan_profit_calculator import FlashLoanProfitResult

logger = logging.getLogger(__name__)


FLASHLOAN_ARB_ABI = [
    {
        "name": "executeFlashLoanArb",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "p",
                "type": "tuple",
                "components": [
                    {"name": "direction", "type": "uint8"},
                    {"name": "quoteToken", "type": "address"},
                    {"name": "flashAmount", "type": "uint256"},
                    {"name": "nativeData", "type": "bytes"},
                    {"name": "nativeRouter", "type": "address"},
                    {"name": "nativeTokenIn", "type": "address"},
                    {
                        "name": "uniLegs",
                        "type": "tuple[]",
                        "components": [
                            {"name": "fee", "type": "uint24"},
                            {"name": "wethAmount", "type": "uint256"},
                        ],
                    },
                    {"name": "minAmountOut", "type": "uint256"},
                    {"name": "wethAmount", "type": "uint256"},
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

_DIR_BUY_NATIVE_SELL_UNI = 0
_DIR_BUY_UNI_SELL_NATIVE = 1


def _hex_to_bytes(hexstr: str) -> bytes:
    h = hexstr[2:] if hexstr.startswith("0x") else hexstr
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


def _legs_from_alloc(alloc_detail: dict, normalize_to: int) -> list[tuple[int, int]]:
    legs: list[tuple[int, int]] = []
    for data in alloc_detail.values():
        fee = int(data.get("fee", 0))
        weth_raw = int(data.get("weth_raw", 0))
        if fee > 0 and weth_raw > 0:
            legs.append((fee, weth_raw))

    total = sum(amount for _, amount in legs)
    diff = int(normalize_to) - total
    if diff != 0 and legs:
        idx = max(range(len(legs)), key=lambda i: legs[i][1])
        fee, amount = legs[idx]
        adjusted = amount + diff
        if adjusted <= 0:
            raise ValueError(f"invalid normalized leg amount: {adjusted}")
        legs[idx] = (fee, adjusted)

    return sorted(legs, key=lambda item: item[0])


class FlashLoanTradeExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = contract_addr or FLASHLOAN_ARBITRAGE_CONTRACT
        if not self._contract_addr:
            raise ValueError(
                "FLASHLOAN_ARBITRAGE_CONTRACT_ADDRESS not set in .env - deploy flash-loan contract first"
            )
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=FLASHLOAN_ARB_ABI,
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
    def _execution_params(pr: FlashLoanProfitResult, fq: FirmQuote) -> tuple:
        if pr.direction == "buy_native_sell_uni":
            direction = _DIR_BUY_NATIVE_SELL_UNI
            normalize_to = fq.amount_out_raw
            expected_raw = pr.min_amount_out_raw
            min_amount_out = expected_raw * (10_000 - SLIPPAGE_BPS) // 10_000
        elif pr.direction == "buy_uni_sell_native":
            direction = _DIR_BUY_UNI_SELL_NATIVE
            normalize_to = fq.amount_in_raw
            min_amount_out = 0
        else:
            raise ValueError(f"Unknown direction: {pr.direction!r}")

        legs = _legs_from_alloc(pr.uni_alloc_detail, normalize_to)
        if not legs:
            raise ValueError("no Uniswap legs in allocation")

        return (
            direction,
            Web3.to_checksum_address(pr.quote_token),
            pr.flash_loan_amount_raw,
            _hex_to_bytes(fq.calldata or "0x"),
            Web3.to_checksum_address(fq.router),
            Web3.to_checksum_address(pr.native_token_in),
            legs,
            min_amount_out,
            pr.weth_amount_raw,
            pr.min_profit_raw,
            fq.expiry,
            fq.value,
            pr.coinbase_bribe_wei,
        )

    def build_tx(
        self,
        pr: FlashLoanProfitResult,
        fq: FirmQuote,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
    ) -> dict:
        params = self._execution_params(pr, fq)
        calldata = self._contract.encodeABI(fn_name="executeFlashLoanArb", args=[params])

        gas_params = gas_params or self._fb.get_gas_params(PRIORITY_FEE_GWEI)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(self._fb.account.address, "pending")

        tx = {
            "to": Web3.to_checksum_address(self._contract_addr),
            "from": self._fb.account.address,
            "data": calldata,
            "gas": FLASHLOAN_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": fq.value + pr.coinbase_bribe_wei,
            **gas_params,
        }
        logger.debug(
            f"Built flash-loan tx: pair={pr.pair_name} dir={pr.direction} "
            f"flash={pr.flash_loan_amount_raw} legs={params[6]} "
            f"minProfit={pr.min_profit_raw}"
        )
        return tx

    async def execute(self, pr: FlashLoanProfitResult, fq: FirmQuote) -> bool:
        logger.info(
            f"Executing flash-loan [{pr.pair_name} {pr.direction}] "
            f"size={pr.size_weth:.4f}W net={pr.net_profit_quote:.2f} {pr.quote_symbol}"
        )

        try:
            self._validate_firm_quote_freshness(fq)
            gas_params = self._fb.get_gas_params(PRIORITY_FEE_GWEI)
            self._validate_gas_cap(gas_params)
            tx = self.build_tx(pr, fq, gas_params=gas_params)
        except Exception as e:
            logger.error(f"flash-loan build_tx failed: {e}")
            return False

        raw_tx = self._fb.sign_transaction(tx)
        try:
            await self._fb.simulate_bundle_async([raw_tx])
        except Exception as e:
            logger.warning(f"Flash-loan bundle simulation rejected, skipping: {e}")
            return False

        try:
            start_block = await self._fb.get_current_block_async()
            included = await self._fb.wait_for_inclusion([raw_tx], start_block)
        except Exception as e:
            logger.error(f"Flash-loan Flashbots submission error: {e}")
            return False

        if included:
            logger.info(
                f"[FLASHLOAN SUCCESS] [{pr.pair_name} {pr.direction}] "
                f"net={pr.net_profit_quote:.2f} {pr.quote_symbol}"
            )
        else:
            logger.warning("[FLASHLOAN MISS] bundle not included")
        return included
