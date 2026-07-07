"""
trade_executor.py - Build and submit arbitrage transactions via Flashbots.

Orchestration for one arbitrage cycle:
  1. build_tx()          → EIP-1559 tx with calldata from ProfitResult + FirmQuote
  2. FlashbotsClient.simulate_bundle_async() → confirm no revert before paying gas
  3. FlashbotsClient.wait_for_inclusion()    → submit + retry up to FLASHBOTS_MAX_BLOCKS

Contract function (ArbitrageBot.executeArbitrage):
  direction    uint8      0 = buy_native_sell_uni, 1 = buy_uni_sell_native
  flashAmount  uint256    USDT raw (6 dec) to flash-borrow from Aave
  nativeData   bytes      calldata forwarded verbatim to the Native Router
  nativeRouter address    Native Router from firm-quote txRequest.target
  poolAmounts  uint256[3] per-pool WETH raw (18 dec) [fee=100, fee=500, fee=3000]
  minAmountOut uint256    dir0: min USDT (6 dec) out from Uniswap total; dir1: unused
  wethAmount   uint256    dir1: exact total WETH raw (= sum(poolAmounts), safety check)
  deadline     uint256    firm-quote expiry (unix timestamp)

Pool order in poolAmounts matches UNISWAP_POOLS in settings.py:
  [0] fee=100  (0.01%)
  [1] fee=500  (0.05%)
  [2] fee=3000 (0.3%)
"""

import logging
import time
from typing import List, Optional

from web3 import Web3

from config.settings import (
    ARBITRAGE_CONTRACT, QUOTE_PROOF_CONTRACT, GAS_LIMIT, SLIPPAGE_BPS,
    PRIORITY_FEE_GWEI, USDT_DECIMALS, UNISWAP_POOLS,
    QUOTE_PROOF_GAS_LIMIT, MAX_FIRM_QUOTE_AGE_MS, MIN_QUOTE_TTL_SECONDS,
    MAX_GAS_PRICE_GWEI,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from optimizer.mev_calculator import ProfitResult

logger = logging.getLogger(__name__)

# Pool names in the order matching UNISWAP_POOLS (and the contract's POOL_FEES array)
_POOL_NAMES: List[str] = [p["name"] for p in UNISWAP_POOLS]  # ["0.01%", "0.05%", "0.3%"]

# ── Contract ABI (executeArbitrage only) ─────────────────────────────────────
# Full ABI lives in contracts/out/ArbitrageBot.sol/ArbitrageBot.json after forge build.
ARBITRAGE_ABI = [
    {
        "name": "executeArbitrage",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "direction",    "type": "uint8"},
            {"name": "flashAmount",  "type": "uint256"},
            {"name": "nativeData",   "type": "bytes"},
            {"name": "nativeRouter", "type": "address"},
            {"name": "poolAmounts",  "type": "uint256[3]"},
            {"name": "minAmountOut", "type": "uint256"},
            {"name": "wethAmount",   "type": "uint256"},
            {"name": "deadline",     "type": "uint256"},
        ],
        "outputs": [],
    }
]

_DIR_BUY_NATIVE_SELL_UNI = 0
_DIR_BUY_UNI_SELL_NATIVE = 1

QUOTE_PROOF_ABI = [
    {
        "name": "proveQuote",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "direction", "type": "uint8"},
            {
                "name": "nativeQuote",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "amountOut", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "quoteIdHash", "type": "bytes32"},
                    {"name": "calldataHash", "type": "bytes32"},
                ],
            },
            {"name": "poolAmounts", "type": "uint256[3]"},
        ],
        "outputs": [],
    }
]


def _pool_amounts_from_alloc(alloc_detail: dict, normalize_to: int) -> List[int]:
    """
    Convert alloc_detail (from 切割法) to a [3]-element list of WETH raw integers
    matching the UNISWAP_POOLS order.  Normalizes the largest pool so the sum
    equals normalize_to exactly (avoids float round-trip discrepancies).
    """
    amounts = [alloc_detail.get(name, {}).get("weth_raw", 0) for name in _POOL_NAMES]
    total = sum(amounts)
    diff = normalize_to - total
    if diff != 0 and any(a > 0 for a in amounts):
        largest = amounts.index(max(amounts))
        amounts[largest] += diff
    return amounts


def _quote_id_hash(fq: FirmQuote) -> bytes:
    orders = fq.raw.get("orders", [])
    quote_id = str(orders[0].get("quoteId", "")) if orders else ""
    return Web3.keccak(text=quote_id)


def _calldata_hash(fq: FirmQuote) -> bytes:
    return Web3.keccak(hexstr=fq.calldata or "0x")


def _hex_to_bytes(hexstr: str) -> bytes:
    h = hexstr[2:] if hexstr.startswith("0x") else hexstr
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


class TradeExecutor:
    """
    High-level orchestrator: given a confirmed ProfitResult + FirmQuote,
    build the transaction, simulate, and submit via Flashbots.

    Usage:
        executor = TradeExecutor()
        success = await executor.execute(profit_result, firm_quote)
    """

    def __init__(self, flashbots_client: Optional[FlashbotsClient] = None):
        self._fb = flashbots_client or FlashbotsClient()
        if not ARBITRAGE_CONTRACT:
            raise ValueError(
                "ARBITRAGE_CONTRACT_ADDRESS not set in .env — deploy contract first"
            )
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(ARBITRAGE_CONTRACT),
            abi=ARBITRAGE_ABI,
        )
        self._proof_contract = None
        if QUOTE_PROOF_CONTRACT and Web3.is_address(QUOTE_PROOF_CONTRACT):
            self._proof_contract = self._fb.w3.eth.contract(
                address=Web3.to_checksum_address(QUOTE_PROOF_CONTRACT),
                abi=QUOTE_PROOF_ABI,
            )

    # ── Transaction construction ──────────────────────────────────────────────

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

    def _execution_args(self, pr: ProfitResult, fq: FirmQuote) -> dict:
        if pr.direction == "buy_native_sell_uni":
            direction = _DIR_BUY_NATIVE_SELL_UNI
            flash_amount = fq.amount_in_raw
            pool_amounts = _pool_amounts_from_alloc(pr.uni_alloc_detail, fq.amount_out_raw)
            weth_amount = fq.amount_out_raw
            expected_uni_raw = int(pr.uni_amount_out * 10 ** USDT_DECIMALS)
            min_amount_out = int(expected_uni_raw * (10_000 - SLIPPAGE_BPS) // 10_000)

        elif pr.direction == "buy_uni_sell_native":
            direction = _DIR_BUY_UNI_SELL_NATIVE
            flash_amount = int(pr.uni_amount_in * 10 ** USDT_DECIMALS)
            pool_amounts = _pool_amounts_from_alloc(pr.uni_alloc_detail, fq.amount_in_raw)
            weth_amount = fq.amount_in_raw
            min_amount_out = 0

        else:
            raise ValueError(f"Unknown direction: {pr.direction!r}")

        return {
            "direction": direction,
            "flash_amount": flash_amount,
            "native_data": _hex_to_bytes(fq.calldata or "0x"),
            "native_router": Web3.to_checksum_address(fq.router),
            "pool_amounts": pool_amounts,
            "min_amount_out": min_amount_out,
            "weth_amount": weth_amount,
            "deadline": fq.expiry,
        }

    def build_tx(
        self,
        pr: ProfitResult,
        fq: FirmQuote,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
    ) -> dict:
        """
        Encode ArbitrageBot.executeArbitrage calldata and return an unsigned
        EIP-1559 tx dict ready for sign_transaction().

        poolAmounts are the exact per-pool WETH raw allocations from the 切割法.
        They are normalized so their sum equals the firm quote's WETH amount
        (fq.amount_out_raw for dir0, fq.amount_in_raw for dir1).

        Slippage protection (SLIPPAGE_BPS = 50 bps = 0.5%):
          dir 0: minAmountOut = expected_uni_usdt_out * (1 - 0.5%)
                 Floor on USDT the contract receives from Uniswap.
          dir 1: minAmountOut = 0 (unused; repay feasibility is the effective check)
        """
        args = self._execution_args(pr, fq)

        calldata = self._contract.encodeABI(
            fn_name="executeArbitrage",
            args=[
                args["direction"],
                args["flash_amount"],
                args["native_data"],
                args["native_router"],
                args["pool_amounts"],
                args["min_amount_out"],
                args["weth_amount"],
                args["deadline"],
            ],
        )

        gas_params = gas_params or self._fb.get_gas_params(PRIORITY_FEE_GWEI)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(
                self._fb.account.address, "pending"
            )

        tx = {
            "to":                   Web3.to_checksum_address(ARBITRAGE_CONTRACT),
            "from":                 self._fb.account.address,
            "data":                 calldata,
            "gas":                  GAS_LIMIT,
            "nonce":                nonce,
            "chainId":              1,
            "type":                 2,
            "value":                fq.value,
            **gas_params,
        }
        logger.debug(
            f"Built tx: dir={args['direction']} flash={args['flash_amount']} "
            f"poolAmounts={args['pool_amounts']} minOut={args['min_amount_out']} "
            f"wethAmount={args['weth_amount']} deadline={args['deadline']}"
        )
        return tx

    def build_quote_proof_tx(
        self,
        pr: ProfitResult,
        fq: FirmQuote,
        nonce: int,
        gas_params: dict,
    ) -> Optional[dict]:
        if self._proof_contract is None:
            return None

        args = self._execution_args(pr, fq)
        native_quote = (
            Web3.to_checksum_address(fq.token_in),
            Web3.to_checksum_address(fq.token_out),
            fq.amount_in_raw,
            fq.amount_out_raw,
            fq.expiry,
            _quote_id_hash(fq),
            _calldata_hash(fq),
        )

        calldata = self._proof_contract.encodeABI(
            fn_name="proveQuote",
            args=[
                args["direction"],
                native_quote,
                args["pool_amounts"],
            ],
        )

        tx = {
            "to": Web3.to_checksum_address(QUOTE_PROOF_CONTRACT),
            "from": self._fb.account.address,
            "data": calldata,
            "gas": QUOTE_PROOF_GAS_LIMIT,
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": 0,
            **gas_params,
        }
        logger.debug(
            f"Built QuoteProof tx: dir={args['direction']} "
            f"poolAmounts={args['pool_amounts']} deadline={fq.expiry}"
        )
        return tx

    # ── Full execution pipeline ───────────────────────────────────────────────

    async def execute(self, pr: ProfitResult, fq: FirmQuote) -> bool:
        """
        Full single-opportunity execution:
          1. Build EIP-1559 transaction
          2. Sign it
          3. Simulate bundle (reject if revert)
          4. Submit via Flashbots + wait for inclusion

        Returns True if the bundle was included on-chain, False otherwise.
        Logs all results; does not raise (caller can poll for next opportunity).
        """
        logger.info(
            f"Executing [{pr.direction}] "
            f"size={pr.size_weth:.2f}W "
            f"net_profit=${pr.net_profit_usdt:.2f}"
        )

        try:
            self._validate_firm_quote_freshness(fq)
            gas_params = self._fb.get_gas_params(PRIORITY_FEE_GWEI)
            self._validate_gas_cap(gas_params)
            nonce = self._fb.w3.eth.get_transaction_count(
                self._fb.account.address, "pending"
            )
            txs = []
            proof_tx = self.build_quote_proof_tx(pr, fq, nonce, gas_params)
            if proof_tx is not None:
                txs.append(proof_tx)
                nonce += 1
            txs.append(self.build_tx(pr, fq, nonce, gas_params))
        except Exception as e:
            logger.error(f"build_tx failed: {e}")
            return False

        raw_txs = [self._fb.sign_transaction(tx) for tx in txs]

        try:
            await self._fb.simulate_bundle_async(raw_txs)
        except Exception as e:
            logger.warning(f"Bundle simulation rejected, skipping: {e}")
            return False

        try:
            start_block = await self._fb.get_current_block_async()
            included = await self._fb.wait_for_inclusion(raw_txs, start_block)
        except Exception as e:
            logger.error(f"Flashbots submission error: {e}")
            return False

        if included:
            logger.info(
                f"[SUCCESS] [{pr.direction}] net_profit=${pr.net_profit_usdt:.2f}"
            )
        else:
            logger.warning(
                f"[MISS] [{pr.direction}] bundle not included after FLASHBOTS_MAX_BLOCKS"
            )
        return included
