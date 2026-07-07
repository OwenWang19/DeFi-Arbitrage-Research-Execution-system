"""Executor helpers for MultiLegSelfDevelopedRouterArb.

This module is isolated from the existing OKX aggregator and direct UniV3 live
executors. It only encodes and validates the self-developed router path:

    USDC flash borrow -> Native firm quote -> WETH split across
    UniV3 USDC/WETH direct and UniV3 DAI/WETH -> LitePSM -> USDC.
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from web3 import Web3

from config.settings import (
    MAX_FIRM_QUOTE_AGE_MS,
    MAX_GAS_PRICE_GWEI,
    MIN_QUOTE_TTL_SECONDS,
)
from executor.callback_trade_executor import (
    MAX_SQRT_RATIO_MINUS_ONE,
    MIN_SQRT_RATIO_PLUS_ONE,
)
from executor.flashbots_client import FlashbotsClient
from feeds.native_rfq import FirmQuote
from optimizer.multileg_self_developed_router import (
    SelfDevelopedFirmQuotePoint,
    SelfDevelopedRouterLeg,
)

DEFAULT_EXECUTOR_WALLET = "0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8"
ZERO_ADDR = "0x0000000000000000000000000000000000000000"

MULTILEG_SELF_DEVELOPED_ROUTER_ABI = [
    {
        "name": "executeArb",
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
                    {"name": "minNativeAmountOut", "type": "uint256"},
                    {
                        "name": "uniLegs",
                        "type": "tuple[]",
                        "components": [
                            {"name": "pool", "type": "address"},
                            {"name": "zeroForOne", "type": "bool"},
                            {"name": "amountSpecified", "type": "int256"},
                            {"name": "sqrtPriceLimitX96", "type": "uint160"},
                            {"name": "outputToken", "type": "uint8"},
                            {"name": "minAmountOut", "type": "uint256"},
                        ],
                    },
                    {"name": "psmGemAmount", "type": "uint256"},
                    {"name": "psmMaxDaiIn", "type": "uint256"},
                    {"name": "minPsmAmountOut", "type": "uint256"},
                    {"name": "minTotalRouterUsdcOut", "type": "uint256"},
                    {"name": "minProfitDelta", "type": "uint256"},
                    {"name": "profitReceiver", "type": "address"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "coinbaseBribeWei", "type": "uint256"},
                    {"name": "maxCoinbaseBribeWei", "type": "uint256"},
                ],
            }
        ],
        "outputs": [],
    }
]


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _hex_to_bytes(hexstr: str | None) -> bytes:
    h = (hexstr or "0x")[2:] if (hexstr or "0x").startswith("0x") else (hexstr or "")
    if len(h) % 2:
        h = "0" + h
    return bytes.fromhex(h)


def _ceil_usdc_raw(value_usdc: float) -> int:
    if value_usdc <= 0:
        return 0
    return int(math.ceil(value_usdc * 1_000_000))


def _floor_bps(value: int, bps: int) -> int:
    if value <= 0:
        return 0
    bps = max(0, min(10_000, int(bps)))
    return value * (10_000 - bps) // 10_000


def _ceil_bps(value: int, bps: int) -> int:
    if value <= 0:
        return 0
    bps = max(0, int(bps))
    return (value * (10_000 + bps) + 9_999) // 10_000


def _checksum_or_zero(addr: str | None) -> str:
    if not addr:
        return ZERO_ADDR
    return Web3.to_checksum_address(addr)


def default_profit_receiver() -> str:
    return (
        os.environ.get("MULTILEG_SELF_DEVELOPED_ROUTER_PROFIT_RECEIVER", "").strip()
        or os.environ.get("MULTILEG_PROFIT_RECEIVER", "").strip()
        or DEFAULT_EXECUTOR_WALLET
    )


@dataclass
class SelfDevelopedRouterExecutionPlan:
    firm_quote: FirmQuote
    firm_quote_point: SelfDevelopedFirmQuotePoint
    profit_receiver: str
    eth_price_usdc: float
    gas_price_wei: int
    gas_units_for_min_profit: int
    bribe_share: float
    min_live_profit_usdc: float
    output_slippage_bps: int
    psm_fee_buffer_bps: int
    coinbase_bribe_wei: int
    planned_gas_usdc: float
    planned_bribe_usdc: float
    min_profit_delta_raw: int
    created_at: float

    @property
    def gross_profit_usdc(self) -> float:
        return float(self.firm_quote_point.profit_usdc_no_gas)

    @property
    def min_profit_delta_usdc(self) -> float:
        return self.min_profit_delta_raw / 1_000_000

    @property
    def post_gas_profit_usdc(self) -> float:
        return self.gross_profit_usdc - self.planned_gas_usdc

    @property
    def expected_net_after_gas_bribe_usdc(self) -> float:
        return self.gross_profit_usdc - self.planned_gas_usdc - self.planned_bribe_usdc

    def to_summary(self) -> dict:
        return {
            "router": "self-developed",
            "firm_quote_router": self.firm_quote.router,
            "firm_quote_amount_in_raw": int(self.firm_quote.amount_in_raw),
            "firm_quote_amount_out_raw": int(self.firm_quote.amount_out_raw),
            "gross_profit_usdc": self.gross_profit_usdc,
            "planned_gas_usdc": self.planned_gas_usdc,
            "planned_bribe_usdc": self.planned_bribe_usdc,
            "min_live_profit_usdc": self.min_live_profit_usdc,
            "min_profit_delta_usdc": self.min_profit_delta_usdc,
            "min_profit_delta_raw": self.min_profit_delta_raw,
            "gas_units_for_min_profit": self.gas_units_for_min_profit,
            "gas_price_wei": self.gas_price_wei,
            "gas_price_gwei": self.gas_price_wei / 1e9,
            "bribe_share": self.bribe_share,
            "coinbase_bribe_wei": self.coinbase_bribe_wei,
            "profit_receiver": self.profit_receiver,
            "output_slippage_bps": self.output_slippage_bps,
            "psm_fee_buffer_bps": self.psm_fee_buffer_bps,
            "legs": [leg.to_dict(self.firm_quote_point.router_quote.weth_in_raw)
                     for leg in self.firm_quote_point.router_quote.legs],
        }


class MultiLegSelfDevelopedRouterExecutor:
    def __init__(
        self,
        flashbots_client: Optional[FlashbotsClient] = None,
        contract_addr: Optional[str] = None,
    ):
        self._fb = flashbots_client or FlashbotsClient()
        self._contract_addr = (
            contract_addr
            or os.environ.get("MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS", "")
        )
        if not self._contract_addr:
            raise ValueError("MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS not set")
        self._contract = self._fb.w3.eth.contract(
            address=Web3.to_checksum_address(self._contract_addr),
            abi=MULTILEG_SELF_DEVELOPED_ROUTER_ABI,
        )

    @property
    def w3(self):
        return self._fb.w3

    @property
    def account_address(self) -> str:
        return self._fb.account.address

    @staticmethod
    def validate_firm_quote_freshness(fq: FirmQuote) -> None:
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
    def screen_gas_price_wei(w3, priority_fee_gwei: float = 1.0) -> int:
        latest = w3.eth.get_block("latest")
        base_fee = int(latest.get("baseFeePerGas", 0))
        priority_fee = Web3.to_wei(priority_fee_gwei, "gwei")
        return int(base_fee * 101 // 100) + int(priority_fee)

    @staticmethod
    def gas_params_101(w3, priority_fee_gwei: float = 1.0) -> dict:
        latest = w3.eth.get_block("latest")
        base_fee = int(latest.get("baseFeePerGas", 0))
        priority_fee = int(Web3.to_wei(priority_fee_gwei, "gwei"))
        max_fee = int(base_fee * 101 // 100) + priority_fee
        return {
            "maxFeePerGas": max_fee,
            "maxPriorityFeePerGas": priority_fee,
        }

    @staticmethod
    def validate_gas_cap(gas_params: dict) -> None:
        max_fee_gwei = Decimal(int(gas_params["maxFeePerGas"])) / Decimal(1_000_000_000)
        if max_fee_gwei > Decimal(MAX_GAS_PRICE_GWEI):
            raise ValueError(
                f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei "
                f"cap={Decimal(MAX_GAS_PRICE_GWEI):.2f}gwei"
            )

    @classmethod
    def build_plan(
        cls,
        *,
        w3,
        firm_quote: FirmQuote,
        firm_quote_point: SelfDevelopedFirmQuotePoint,
        profit_receiver: str | None = None,
        eth_price_usdc: float | None = None,
        gas_units_for_min_profit: int | None = None,
        gas_price_wei: int | None = None,
        priority_fee_gwei: float | None = None,
        bribe_share: float | None = None,
        min_live_profit_usdc: float | None = None,
        output_slippage_bps: int | None = None,
        psm_fee_buffer_bps: int | None = None,
    ) -> SelfDevelopedRouterExecutionPlan:
        if firm_quote.calldata in ("", None, "0x"):
            raise ValueError("firm quote calldata missing")
        if firm_quote.router.lower() != firm_quote_point.router.lower():
            raise ValueError("firm quote router mismatch")
        if int(firm_quote.amount_in_raw) != int(firm_quote_point.amount_in_raw):
            raise ValueError("firm quote amountIn mismatch")
        if int(firm_quote.amount_out_raw) != int(firm_quote_point.amount_out_raw):
            raise ValueError("firm quote amountOut mismatch")

        priority_fee_gwei = (
            float(priority_fee_gwei)
            if priority_fee_gwei is not None
            else _env_float("SELF_DEVELOPED_ROUTER_PRIORITY_FEE_GWEI",
                            _env_float("MULTILEG_PRIORITY_FEE_GWEI", 1.0))
        )
        gas_price_wei = gas_price_wei or cls.screen_gas_price_wei(w3, priority_fee_gwei)
        gas_units = int(gas_units_for_min_profit or _env_int(
            "SELF_DEVELOPED_ROUTER_SCREEN_GAS_UNITS",
            900_000,
        ))
        eth_price = float(eth_price_usdc if eth_price_usdc is not None else _env_float("MULTILEG_ETH_PRICE", 1900.0))
        bribe_share_f = float(bribe_share if bribe_share is not None else _env_float(
            "SELF_DEVELOPED_ROUTER_BRIBE_SHARE",
            0.70,
        ))
        min_live_profit = float(min_live_profit_usdc if min_live_profit_usdc is not None else _env_float(
            "SELF_DEVELOPED_ROUTER_MIN_LIVE_PROFIT_USDC",
            _env_float("MULTILEG_ANCHORED_MARGIN_USDC", 0.5),
        ))
        output_bps = int(output_slippage_bps if output_slippage_bps is not None else _env_int(
            "SELF_DEVELOPED_ROUTER_OUTPUT_SLIPPAGE_BPS",
            0,
        ))
        psm_buffer_bps = int(psm_fee_buffer_bps if psm_fee_buffer_bps is not None else _env_int(
            "SELF_DEVELOPED_ROUTER_PSM_FEE_BUFFER_BPS",
            1,
        ))

        gas_usdc = (float(gas_units) * float(gas_price_wei) / 1e18) * eth_price
        post_gas = float(firm_quote_point.profit_usdc_no_gas) - gas_usdc
        desired_bribe_usdc = max(0.0, post_gas) * max(0.0, bribe_share_f)
        bribe_wei = int(desired_bribe_usdc / eth_price * 1e18) if eth_price > 0 else 0
        planned_bribe_usdc = bribe_wei / 1e18 * eth_price
        min_profit_delta_usdc = gas_usdc + planned_bribe_usdc + min_live_profit

        return SelfDevelopedRouterExecutionPlan(
            firm_quote=firm_quote,
            firm_quote_point=firm_quote_point,
            profit_receiver=_checksum_or_zero(profit_receiver or default_profit_receiver()),
            eth_price_usdc=eth_price,
            gas_price_wei=int(gas_price_wei),
            gas_units_for_min_profit=gas_units,
            bribe_share=bribe_share_f,
            min_live_profit_usdc=min_live_profit,
            output_slippage_bps=output_bps,
            psm_fee_buffer_bps=psm_buffer_bps,
            coinbase_bribe_wei=bribe_wei,
            planned_gas_usdc=gas_usdc,
            planned_bribe_usdc=planned_bribe_usdc,
            min_profit_delta_raw=_ceil_usdc_raw(min_profit_delta_usdc),
            created_at=time.time(),
        )

    @staticmethod
    def _leg_tuple(leg: SelfDevelopedRouterLeg, output_slippage_bps: int) -> tuple:
        output_token = 0 if leg.route == "direct_usdc" else 1
        expected_out = leg.usdc_out_raw if output_token == 0 else leg.dai_out_raw
        sqrt_price_limit = MIN_SQRT_RATIO_PLUS_ONE if leg.zero_for_one else MAX_SQRT_RATIO_MINUS_ONE
        return (
            Web3.to_checksum_address(leg.pool_address),
            bool(leg.zero_for_one),
            int(leg.weth_in_raw),
            int(sqrt_price_limit),
            output_token,
            _floor_bps(int(expected_out), output_slippage_bps),
        )

    @staticmethod
    def execution_params(plan: SelfDevelopedRouterExecutionPlan) -> tuple:
        fq = plan.firm_quote
        quote = plan.firm_quote_point.router_quote
        uni_legs = [
            MultiLegSelfDevelopedRouterExecutor._leg_tuple(leg, plan.output_slippage_bps)
            for leg in quote.legs
        ]
        dai_legs = [leg for leg in quote.legs if leg.route == "dai_psm"]
        psm_gem_amount = sum(int(leg.usdc_out_raw) for leg in dai_legs)
        psm_dai_in = sum(int(leg.dai_out_raw) for leg in dai_legs)
        psm_max_dai_in = _ceil_bps(psm_dai_in, plan.psm_fee_buffer_bps)
        min_router_out = _floor_bps(int(quote.usdc_out_raw), plan.output_slippage_bps)

        return (
            int(fq.amount_in_raw),
            Web3.to_checksum_address(fq.router),
            _hex_to_bytes(fq.calldata),
            int(fq.value),
            int(fq.amount_out_raw),
            uni_legs,
            int(psm_gem_amount),
            int(psm_max_dai_in),
            int(psm_gem_amount),
            int(min_router_out),
            int(plan.min_profit_delta_raw),
            Web3.to_checksum_address(plan.profit_receiver),
            int(fq.expiry),
            int(plan.coinbase_bribe_wei),
            int(plan.coinbase_bribe_wei),
        )

    def encode_calldata(self, plan: SelfDevelopedRouterExecutionPlan) -> str:
        return self._contract.encodeABI(
            fn_name="executeArb",
            args=[self.execution_params(plan)],
        )

    def call_tx(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        from_addr: str | None = None,
        gas_limit: int | None = None,
        gas_params: dict | None = None,
        nonce: int | None = None,
    ) -> dict:
        tx = {
            "from": Web3.to_checksum_address(from_addr or self.account_address),
            "to": Web3.to_checksum_address(self._contract_addr),
            "data": self.encode_calldata(plan),
            "value": int(plan.firm_quote.value) + int(plan.coinbase_bribe_wei),
        }
        if gas_limit:
            tx["gas"] = int(gas_limit)
        if gas_params:
            tx.update(gas_params)
        if nonce is not None:
            tx["nonce"] = int(nonce)
        return tx

    def calldata_diagnostics(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        from_addr: str | None = None,
    ) -> dict:
        call_tx = self.call_tx(plan, from_addr=from_addr)
        fq = plan.firm_quote
        native_calldata = fq.calldata or "0x"
        execute_calldata = call_tx["data"]
        return {
            "execute_arb_call_tx": {
                "from": call_tx["from"],
                "to": call_tx["to"],
                "value": int(call_tx["value"]),
                "data": execute_calldata,
                "calldata_bytes": (len(execute_calldata) - 2) // 2
                if execute_calldata.startswith("0x")
                else len(execute_calldata) // 2,
            },
            "native_firm_quote": {
                "token_in": fq.token_in,
                "token_out": fq.token_out,
                "amount_in_raw": int(fq.amount_in_raw),
                "amount_out_raw": int(fq.amount_out_raw),
                "amount_in_human": fq.amount_in_human,
                "amount_out_human": fq.amount_out_human,
                "router": fq.router,
                "value": int(fq.value),
                "expiry": int(fq.expiry),
                "fetched_at": fq.fetched_at,
                "calldata": native_calldata,
                "calldata_bytes": (len(native_calldata) - 2) // 2
                if native_calldata.startswith("0x")
                else len(native_calldata) // 2,
            },
        }

    def eth_call(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        from_addr: str | None = None,
        block_identifier: str | int = "latest",
    ) -> dict:
        self.validate_firm_quote_freshness(plan.firm_quote)
        call_tx = self.call_tx(plan, from_addr=from_addr)
        started = time.time()
        result = {
            "ok": False,
            "elapsed_ms": None,
            "calldata_bytes": (len(call_tx["data"]) - 2) // 2,
        }
        try:
            ret = self._fb.w3.eth.call(call_tx, block_identifier)
        except Exception as exc:
            result["elapsed_ms"] = (time.time() - started) * 1000
            result["revert"] = str(exc)
            return result
        result["elapsed_ms"] = (time.time() - started) * 1000
        result["ok"] = True
        result["return"] = ret.hex()
        return result

    def estimate_gas(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        from_addr: str | None = None,
    ) -> int:
        self.validate_firm_quote_freshness(plan.firm_quote)
        return int(self._fb.w3.eth.estimate_gas(self.call_tx(plan, from_addr=from_addr)))

    def rebuild_with_estimated_gas(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        gas_estimate: int,
        multiplier: float | None = None,
    ) -> SelfDevelopedRouterExecutionPlan:
        mult = float(multiplier if multiplier is not None else _env_float(
            "SELF_DEVELOPED_ROUTER_GAS_MULTIPLIER",
            1.15,
        ))
        strict_gas_units = int(math.ceil(int(gas_estimate) * max(1.0, mult)))
        return self.build_plan(
            w3=self._fb.w3,
            firm_quote=plan.firm_quote,
            firm_quote_point=plan.firm_quote_point,
            profit_receiver=plan.profit_receiver,
            eth_price_usdc=plan.eth_price_usdc,
            gas_units_for_min_profit=strict_gas_units,
            gas_price_wei=plan.gas_price_wei,
            bribe_share=plan.bribe_share,
            min_live_profit_usdc=plan.min_live_profit_usdc,
            output_slippage_bps=plan.output_slippage_bps,
            psm_fee_buffer_bps=plan.psm_fee_buffer_bps,
        )

    def build_tx(
        self,
        plan: SelfDevelopedRouterExecutionPlan,
        nonce: Optional[int] = None,
        gas_params: Optional[dict] = None,
        gas_limit: Optional[int] = None,
    ) -> dict:
        self.validate_firm_quote_freshness(plan.firm_quote)
        priority_fee_gwei = _env_float("SELF_DEVELOPED_ROUTER_PRIORITY_FEE_GWEI", 1.0)
        gas_params = gas_params or self.gas_params_101(self._fb.w3, priority_fee_gwei)
        self.validate_gas_cap(gas_params)
        if nonce is None:
            nonce = self._fb.w3.eth.get_transaction_count(self.account_address, "pending")
        tx_gas_limit = gas_limit or _env_int("SELF_DEVELOPED_ROUTER_TX_GAS_LIMIT", 1_200_000)
        return {
            "to": Web3.to_checksum_address(self._contract_addr),
            "from": self.account_address,
            "data": self.encode_calldata(plan),
            "gas": int(tx_gas_limit),
            "nonce": nonce,
            "chainId": 1,
            "type": 2,
            "value": int(plan.firm_quote.value) + int(plan.coinbase_bribe_wei),
            **gas_params,
        }
