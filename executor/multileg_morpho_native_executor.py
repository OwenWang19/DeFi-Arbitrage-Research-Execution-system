"""
multileg_morpho_native_executor.py
==================================

Calldata builder + dry-run simulator for the independent multi-leg Morpho/Native
arbitrage line. Turns a detector `Candidate` into the on-chain
`MultiLegMorphoNativeArb.executeArb(ExecuteParams)` call, simulates it, and
(only behind an explicit double-gated flag) can submit it.

SAFETY MODEL (see docs/strategies/multileg-morpho-native.md):
  * Default mode is DRY-RUN. Nothing is signed or sent.
  * Fork / eth_call simulation and gas estimation are the primary outputs.
  * Live submission requires BOTH `--live-submit` AND env
    `MULTILEG_I_UNDERSTAND_LIVE=1`. Without both, submit is refused.
  * This module imports only read-only helpers; it does not call into or mutate
    the live callback router / curve router / aggregator strategy code paths.
  * Per-leg calldata is built by venue-specific builders. DexAggregator consumes
    exact swap calldata returned by a vetted quote adapter; builders that cannot
    yet produce safe calldata (LI.FI, Uni V4) raise a clear NotExecutable error
    instead of guessing calldata.

The contract is venue-agnostic (generic CALL to allowlisted targets), so adding
a venue means adding a calldata builder here + allowlisting its target/spender
on-chain — no contract change required.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

try:
    from eth_abi import encode as abi_encode
    from eth_abi import decode as abi_decode
    from eth_utils import function_abi_to_4byte_selector, keccak
except ModuleNotFoundError as exc:  # pragma: no cover - import-time operator help
    missing = exc.name or "eth_abi/eth_utils"
    raise SystemExit(
        f"Missing Python dependency '{missing}'. Install the strategy runtime with:\n"
        f"  python3 -m pip install -r requirements.txt\n"
        f"or run inside the repo's configured virtualenv."
    ) from exc

from optimizer.multileg_morpho_native_detector import (
    Candidate,
    LegQuote,
    TOKENS,
    VENUES,
)

logger = logging.getLogger("multileg_executor")

ZERO_ADDR = "0x0000000000000000000000000000000000000000"

# ─── Contract ABI (must match contracts/src/MultiLegMorphoNativeArb.sol) ──────

ROUTE_STEP_TUPLE = "(address,uint256,bytes,address,address,uint256,bytes32)"
BALANCE_CHECK_TUPLE = "(address[],uint256[],address,address[],uint256[],bool)"
EXECUTE_PARAMS_TUPLE = (
    f"(address,uint256,{ROUTE_STEP_TUPLE}[],{BALANCE_CHECK_TUPLE},address,uint256,uint256,uint256,address)"
)

EXECUTE_ARB_ABI = {
    "name": "executeArb",
    "type": "function",
    "stateMutability": "payable",
    "inputs": [
        {
            "name": "p",
            "type": "tuple",
            "components": [
                {"name": "flashToken", "type": "address"},
                {"name": "flashAmount", "type": "uint256"},
                {
                    "name": "steps",
                    "type": "tuple[]",
                    "components": [
                        {"name": "target", "type": "address"},
                        {"name": "value", "type": "uint256"},
                        {"name": "callData", "type": "bytes"},
                        {"name": "approveToken", "type": "address"},
                        {"name": "approveSpender", "type": "address"},
                        {"name": "approveAmount", "type": "uint256"},
                        {"name": "descriptionHash", "type": "bytes32"},
                    ],
                },
                {
                    "name": "check",
                    "type": "tuple",
                    "components": [
                        {"name": "tokens", "type": "address[]"},
                        {"name": "minFinalBalance", "type": "uint256[]"},
                        {"name": "profitReceiver", "type": "address"},
                        {"name": "sweepTokens", "type": "address[]"},
                        {"name": "minProfitDelta", "type": "uint256[]"},
                        {"name": "useStartBalance", "type": "bool"},
                    ],
                },
                {"name": "builderRecipient", "type": "address"},
                {"name": "builderPaymentWei", "type": "uint256"},
                {"name": "maxBuilderPaymentWei", "type": "uint256"},
                {"name": "deadline", "type": "uint256"},
                {"name": "requiredTarget", "type": "address"},
            ],
        }
    ],
    "outputs": [],
}

EXECUTE_ARB_SELECTOR = function_abi_to_4byte_selector(EXECUTE_ARB_ABI)


# ─── Route step / params containers ──────────────────────────────────────────

@dataclass
class RouteStep:
    target: str
    value: int
    call_data: bytes
    approve_token: str
    approve_spender: str
    approve_amount: int
    description_hash: bytes

    def as_tuple(self):
        return (
            _addr(self.target), self.value, self.call_data,
            _addr(self.approve_token), _addr(self.approve_spender),
            self.approve_amount, self.description_hash,
        )


@dataclass
class ExecuteParams:
    flash_token: str
    flash_amount: int
    steps: list[RouteStep]
    check_tokens: list[str]
    check_min_final: list[int]
    profit_receiver: str
    sweep_tokens: list[str]
    check_min_profit_delta: list[int]
    check_use_start_balance: bool
    builder_recipient: str
    builder_payment_wei: int
    max_builder_payment_wei: int
    deadline: int
    required_target: str

    def as_tuple(self):
        return (
            _addr(self.flash_token),
            self.flash_amount,
            [s.as_tuple() for s in self.steps],
            (
                [_addr(t) for t in self.check_tokens],
                self.check_min_final,
                _addr(self.profit_receiver),
                [_addr(t) for t in self.sweep_tokens],
                self.check_min_profit_delta,
                self.check_use_start_balance,
            ),
            _addr(self.builder_recipient),
            self.builder_payment_wei,
            self.max_builder_payment_wei,
            self.deadline,
            _addr(self.required_target),
        )

    def total_value_wei(self) -> int:
        return sum(s.value for s in self.steps) + self.builder_payment_wei


class NotExecutable(Exception):
    """Raised when a leg cannot be turned into safe calldata yet."""


def _addr(a: str) -> str:
    if not a:
        return ZERO_ADDR
    return a


def _tok_addr(symbol: str) -> str:
    return TOKENS[symbol]["address"]


def _raw_from_human(symbol: str, amount: float | int | str) -> int:
    return int(float(amount) * 10 ** TOKENS[symbol]["decimals"])


def _event_loop():
    import asyncio
    try:
        return asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def _run_async(coro):
    loop = _event_loop()
    if loop.is_running():
        raise RuntimeError("Cannot synchronously run async task while event loop is running")
    return loop.run_until_complete(coro)


# ─── Per-venue calldata builders ─────────────────────────────────────────────

class CalldataBuilder:
    """Builds the (target, calldata, approve_spender) for a leg. Builders that
    cannot yet build SAFE calldata raise NotExecutable with a clear reason."""

    ready = False
    name = "base"

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        raise NotImplementedError


class LitePsmBuilder(CalldataBuilder):
    """DssLitePsm sellGem(usr, gemAmt) / buyGem(usr, gemAmt). USDC<->DAI.

    sellGem: pull USDC from caller -> mint/transfer DAI to `usr`. Approve PSM USDC.
    buyGem:  pull DAI from caller  -> transfer USDC (gemAmt) to `usr`. Approve PSM DAI.
    tin/tout assumed 0; executor should verify on-chain before live use.
    """

    ready = True
    name = "LitePSM"
    SELL_GEM = function_abi_to_4byte_selector(
        {"name": "sellGem", "type": "function",
         "inputs": [{"name": "usr", "type": "address"}, {"name": "gemAmt", "type": "uint256"}]}
    )
    BUY_GEM = function_abi_to_4byte_selector(
        {"name": "buyGem", "type": "function",
         "inputs": [{"name": "usr", "type": "address"}, {"name": "gemAmt", "type": "uint256"}]}
    )

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        psm = VENUES["LITE_PSM_USDC"]
        if leg.token_in == "USDC" and leg.token_out == "DAI":
            # gemAmt is in USDC (6dec) raw units
            gem_amt = leg.amount_in_raw
            data = self.SELL_GEM + abi_encode(["address", "uint256"], [contract_addr, gem_amt])
            approve_token = _tok_addr("USDC")
        elif leg.token_in == "DAI" and leg.token_out == "USDC":
            # buyGem: gemAmt is desired USDC out (6dec)
            gem_amt = leg.amount_out_raw
            data = self.BUY_GEM + abi_encode(["address", "uint256"], [contract_addr, gem_amt])
            approve_token = _tok_addr("DAI")
        else:
            raise NotExecutable(f"LitePSM unsupported pair {leg.token_in}->{leg.token_out}")
        return RouteStep(
            target=psm, value=0, call_data=data,
            approve_token=approve_token, approve_spender=psm,
            approve_amount=leg.amount_in_raw,
            description_hash=keccak(text=f"LitePSM:{leg.token_in}->{leg.token_out}"),
        )


class UniV3Builder(CalldataBuilder):
    """Uniswap V3 SwapRouter.exactInputSingle. Requires a fee tier (extra['fee']).

    Implemented as ABI-correct calldata. Marked ready, but the detector must
    supply a real quoted amount_out (with slippage) so amountOutMinimum is safe.
    """

    ready = True
    name = "UniV3"
    EXACT_INPUT_SINGLE = function_abi_to_4byte_selector(
        {
            "name": "exactInputSingle", "type": "function",
            "inputs": [{
                "name": "params", "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "recipient", "type": "address"},
                    {"name": "deadline", "type": "uint256"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "amountOutMinimum", "type": "uint256"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            }],
        }
    )

    def __init__(self, slippage_bps: float = 30.0):
        self.slippage_bps = slippage_bps

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        fee = int(leg.extra.get("fee", 500))
        min_out = int(leg.amount_out_raw * (1.0 - self.slippage_bps / 10_000.0))
        params = (
            _tok_addr(leg.token_in), _tok_addr(leg.token_out), fee, contract_addr,
            deadline, leg.amount_in_raw, min_out, 0,
        )
        data = self.EXACT_INPUT_SINGLE + abi_encode(
            ["(address,address,uint24,address,uint256,uint256,uint256,uint160)"], [params]
        )
        router = VENUES["UNIV3_ROUTER"]
        return RouteStep(
            target=router, value=0, call_data=data,
            approve_token=_tok_addr(leg.token_in), approve_spender=router,
            approve_amount=leg.amount_in_raw,
            description_hash=keccak(text=f"UniV3:{leg.token_in}->{leg.token_out}:{fee}"),
        )


class NativeFirmQuoteBuilder(CalldataBuilder):
    """Native leg: calldata comes from the /firm-quote response at submit time.

    Two modes:
      * live  : fetch firm-quote (target + calldata + value) via read-only RFQ
                client. Quote TTL ~15s, so fetch immediately before submit.
      * offline/test : encode a deterministic placeholder swap calldata so the
                full ExecuteParams ABI encoding can be validated without network.
    """

    ready = True
    name = "Native"
    # placeholder selector matching the test MockSwap.swap(address,address,uint256,uint256)
    PLACEHOLDER_SWAP = function_abi_to_4byte_selector(
        {"name": "swap", "type": "function",
         "inputs": [{"name": "tokenIn", "type": "address"}, {"name": "tokenOut", "type": "address"},
                    {"name": "amountIn", "type": "uint256"}, {"name": "amountOut", "type": "uint256"}]}
    )

    def __init__(self, mode: str = "offline", rfq_client=None, taker: Optional[str] = None,
                 native_router: Optional[str] = None):
        self.mode = mode
        self.rfq_client = rfq_client
        self.taker = taker
        self.native_router = native_router or VENUES.get("NATIVE_ROUTER") or ""

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        if leg.calldata and leg.call_target:
            target = leg.call_target
            spender = leg.approve_spender or target
            data = leg.calldata[2:] if leg.calldata.startswith("0x") else leg.calldata
            return RouteStep(
                target=target,
                value=leg.value_wei,
                call_data=bytes.fromhex(data),
                approve_token=_tok_addr(leg.token_in),
                approve_spender=spender,
                approve_amount=leg.amount_in_raw,
                description_hash=keccak(text=f"Native(locked):{leg.token_in}->{leg.token_out}"),
            )
        if self.mode == "live":
            return self._build_live(leg, contract_addr)
        # offline / test: deterministic placeholder calldata to an (allowlisted)
        # native router target. NOT for live submission.
        target = self.native_router or "0x000000000000000000000000000000000000dEaD"
        data = self.PLACEHOLDER_SWAP + abi_encode(
            ["address", "address", "uint256", "uint256"],
            [_tok_addr(leg.token_in), _tok_addr(leg.token_out), leg.amount_in_raw, leg.amount_out_raw],
        )
        return RouteStep(
            target=target, value=0, call_data=data,
            approve_token=_tok_addr(leg.token_in), approve_spender=target,
            approve_amount=leg.amount_in_raw,
            description_hash=keccak(text=f"Native(placeholder):{leg.token_in}->{leg.token_out}"),
        )

    def _build_live(self, leg: LegQuote, contract_addr: str) -> RouteStep:
        if self.rfq_client is None:
            raise NotExecutable("native_live_requires_rfq_client")
        fq = _run_async(
            self.rfq_client.get_firm_quote(
                token_in=_tok_addr(leg.token_in),
                token_out=_tok_addr(leg.token_out),
                amount_raw=leg.amount_in_raw,
                taker=contract_addr,
            )
        )
        if not fq.calldata or fq.calldata == "0x":
            raise NotExecutable("native_firm_quote_empty_calldata")
        target = fq.router
        return RouteStep(
            target=target, value=fq.value, call_data=bytes.fromhex(fq.calldata[2:]),
            approve_token=_tok_addr(leg.token_in), approve_spender=target,
            approve_amount=leg.amount_in_raw,
            description_hash=keccak(text=f"Native(firm):{leg.token_in}->{leg.token_out}"),
        )


class AggregatorBuilder(CalldataBuilder):
    """Use executable calldata returned by a vetted aggregator quote adapter.

    The detector must populate call_target, approve_spender, calldata, and
    value_wei from an exact swap endpoint. This builder deliberately does not
    synthesize aggregator calldata.
    """

    ready = True
    name = "DexAggregator"

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        target = leg.call_target or leg.extra.get("router") or ""
        spender = leg.approve_spender or leg.extra.get("approval_spender") or target
        calldata = leg.calldata or ""
        if not target:
            raise NotExecutable("aggregator_missing_call_target")
        if not spender:
            raise NotExecutable("aggregator_missing_approval_spender")
        if not calldata or calldata == "0x":
            raise NotExecutable("aggregator_empty_calldata")
        if leg.value_wei < 0:
            raise NotExecutable("aggregator_negative_value")
        return RouteStep(
            target=target,
            value=leg.value_wei,
            call_data=bytes.fromhex(calldata[2:] if calldata.startswith("0x") else calldata),
            approve_token=_tok_addr(leg.token_in),
            approve_spender=spender,
            approve_amount=leg.amount_in_raw,
            description_hash=keccak(text=f"DexAggregator:{leg.extra.get('provider', 'unknown')}:{leg.token_in}->{leg.token_out}"),
        )


class StubBuilder(CalldataBuilder):
    ready = False

    def __init__(self, name: str, reason: str):
        self.name = name
        self.reason = reason

    def build(self, leg: LegQuote, contract_addr: str, deadline: int) -> RouteStep:
        raise NotExecutable(f"{self.name}_builder_disabled: {self.reason}")


def default_builders(native_mode: str = "offline", rfq_client=None, taker: Optional[str] = None,
                     native_router: Optional[str] = None, uni_slippage_bps: float = 30.0) -> dict:
    return {
        "LitePSM": LitePsmBuilder(),
        "UniV3": UniV3Builder(slippage_bps=uni_slippage_bps),
        "Native": NativeFirmQuoteBuilder(mode=native_mode, rfq_client=rfq_client, taker=taker,
                                         native_router=native_router),
        "DexAggregator": AggregatorBuilder(),
        "LI.FI": StubBuilder("LI.FI", "lifi_calldata_builder_todo"),
        "UniV4": StubBuilder("UniV4", "univ4_calldata_builder_todo"),
    }


# ─── Executor ────────────────────────────────────────────────────────────────

class MultiLegExecutor:
    def __init__(
        self,
        contract_addr: str,
        builders: dict,
        eth_price_usdc: float = 3000.0,
        min_profit_usdc: float = 1.0,
        rpc_url: Optional[str] = None,
    ):
        self.contract_addr = contract_addr
        self.builders = builders
        self.eth_price = eth_price_usdc
        self.min_profit_usdc = min_profit_usdc
        self.rpc_url = rpc_url
        self._w3 = None  # lazy

    # ── candidate -> ExecuteParams ───────────────────────────────────────────

    def build_params(
        self,
        cand: Candidate,
        profit_receiver: str,
        deadline_offset_s: int = 120,
        use_flash: bool = True,
    ) -> ExecuteParams:
        if cand.rejected:
            raise NotExecutable(f"candidate_rejected: {cand.reject_reason}")

        deadline = int(time.time()) + deadline_offset_s
        steps: list[RouteStep] = []
        required_target = ZERO_ADDR
        for leg in cand.legs:
            builder = self.builders.get(leg.venue)
            if builder is None or not builder.ready:
                reason = getattr(builder, "reason", "no_builder") if builder else "no_builder"
                raise NotExecutable(f"{leg.venue}: {reason}")
            step = builder.build(leg, self.contract_addr, deadline)
            steps.append(step)
            if leg.venue == "Native" and required_target == ZERO_ADDR:
                required_target = step.target

        if required_target == ZERO_ADDR:
            raise NotExecutable("native_required_target_missing")

        flash_token = cand.flash_token
        flash_amount = cand.working_capital_raw if use_flash else 0

        # Protect all core inventory tokens by default. address(0) represents
        # native ETH so builder-payment leftovers / tx.value dust are swept too.
        # The contract snapshots balances at execution start and requires final
        # >= start + per-token minProfitDelta (+ flash repay for the flash token
        # while still held).
        symbols = ["USDC", "USDT", "DAI", "WETH"]
        check_tokens = [_tok_addr(s) for s in symbols] + [ZERO_ADDR]
        check_min = [0 for _ in check_tokens]
        check_min_profit_delta = [0 for _ in check_tokens]
        final_token = self._primary_profit_symbol(cand, symbols)
        if final_token in symbols:
            min_profit_usdc = max(self.min_profit_usdc, float(getattr(cand, "margin_usdc", 0.0) or 0.0))
            check_min_profit_delta[symbols.index(final_token)] = self._usdc_to_raw(final_token, min_profit_usdc)

        sweep_tokens = [_tok_addr(s) for s in symbols] + [ZERO_ADDR]

        # Builder payment: pay a share of post-gas edge; hard-cap at post-gas edge.
        post_gas_edge_usdc = max(0.0, cand.gross_edge_usdc - cand.gas_cost_usdc)
        builder_payment_wei = self._usdc_to_wei(cand.bribe_usdc)
        max_builder_payment_wei = self._usdc_to_wei(post_gas_edge_usdc)
        if builder_payment_wei > max_builder_payment_wei:
            builder_payment_wei = max_builder_payment_wei

        return ExecuteParams(
            flash_token=_tok_addr(flash_token),
            flash_amount=flash_amount,
            steps=steps,
            check_tokens=check_tokens,
            check_min_final=check_min,
            profit_receiver=profit_receiver,
            sweep_tokens=sweep_tokens,
            check_min_profit_delta=check_min_profit_delta,
            check_use_start_balance=True,
            builder_recipient=ZERO_ADDR,  # 0 => block.coinbase
            builder_payment_wei=builder_payment_wei,
            max_builder_payment_wei=max_builder_payment_wei,
            deadline=deadline,
            required_target=required_target,
        )

    @staticmethod
    def _primary_profit_symbol(cand: Candidate, symbols: list[str]) -> str:
        positives: list[tuple[str, float]] = []
        for symbol, value in (cand.profit_basket_usdc or {}).items():
            try:
                value_f = float(value)
            except (TypeError, ValueError):
                continue
            if symbol in symbols and value_f > 0:
                positives.append((symbol, value_f))
        if positives:
            positives.sort(key=lambda x: x[1], reverse=True)
            return positives[0][0]
        return cand.legs[-1].token_out if cand.legs else cand.flash_token

    def _usdc_to_wei(self, usdc: float) -> int:
        if self.eth_price <= 0:
            return 0
        return int((usdc / self.eth_price) * 1e18)

    def wei_to_usdc(self, wei_amount: int) -> float:
        if self.eth_price <= 0:
            return 0.0
        return (float(wei_amount) / 1e18) * self.eth_price

    def _usdc_to_raw(self, symbol: str, usdc: float) -> int:
        if symbol == "WETH":
            if self.eth_price <= 0:
                return 0
            return int((usdc / self.eth_price) * 10 ** TOKENS[symbol]["decimals"])
        return int(usdc * 10 ** TOKENS[symbol]["decimals"])

    def enforce_min_profit_delta_usdc(
        self,
        params: ExecuteParams,
        cand: Candidate,
        min_profit_usdc: float,
    ) -> dict:
        """Raise the primary profit token BalanceCheck gate in-place.

        This is used after the first eth_call/estimate_gas pass: once the
        candidate has a per-call gas estimate, the submitter can require the
        on-chain token surplus to cover gas + builder payment + margin.
        """
        symbols = ["USDC", "USDT", "DAI", "WETH"]
        final_token = self._primary_profit_symbol(cand, symbols)
        if final_token not in symbols:
            raise NotExecutable(f"unsupported_profit_token_for_strict_gate:{final_token}")
        token_addr = _tok_addr(final_token)
        try:
            idx = params.check_tokens.index(token_addr)
        except ValueError as exc:
            raise NotExecutable(f"profit_token_missing_from_balance_check:{final_token}") from exc
        raw_delta = self._usdc_to_raw(final_token, max(0.0, float(min_profit_usdc)))
        old_raw_delta = int(params.check_min_profit_delta[idx])
        params.check_min_profit_delta[idx] = max(old_raw_delta, raw_delta)
        return {
            "profit_token": final_token,
            "profit_token_address": token_addr,
            "index": idx,
            "old_min_profit_delta_raw": old_raw_delta,
            "new_min_profit_delta_raw": int(params.check_min_profit_delta[idx]),
            "requested_min_profit_usdc": float(min_profit_usdc),
        }

    # ── ABI encoding ─────────────────────────────────────────────────────────

    def encode_calldata(self, params: ExecuteParams) -> bytes:
        encoded = abi_encode([EXECUTE_PARAMS_TUPLE], [params.as_tuple()])
        return EXECUTE_ARB_SELECTOR + encoded

    def decode_calldata(self, calldata: bytes) -> tuple:
        """Round-trip decode (sanity check that encoding matches the ABI)."""
        return abi_decode([EXECUTE_PARAMS_TUPLE], calldata[4:])

    # ── simulation (requires RPC; e.g. anvil --fork-url $ETH_RPC_HTTP) ────────

    def _w3_conn(self):
        if self._w3 is None:
            from web3 import Web3
            url = self.rpc_url or os.environ.get("ETH_RPC_HTTP", "")
            if not url:
                raise RuntimeError("No RPC url (set --rpc or ETH_RPC_HTTP) for simulation.")
            self._w3 = Web3(Web3.HTTPProvider(url))
        return self._w3

    def simulate(self, params: ExecuteParams, from_addr: str) -> dict:
        """eth_call + gas estimate against the configured RPC/fork. Read-only."""
        w3 = self._w3_conn()
        calldata = "0x" + self.encode_calldata(params).hex()
        call_tx = {
            "from": w3.to_checksum_address(from_addr),
            "to": w3.to_checksum_address(self.contract_addr),
            "data": calldata,
            "value": params.total_value_wei(),
        }
        result = {"ok": False, "calldata_bytes": (len(calldata) - 2) // 2}
        try:
            ret = w3.eth.call(call_tx, "latest")
            result["ok"] = True
            result["return"] = ret.hex()
        except Exception as exc:
            result["revert"] = str(exc)
            return result
        try:
            result["gas_estimate"] = int(w3.eth.estimate_gas(call_tx))
        except Exception as exc:
            result["gas_estimate_error"] = str(exc)
        return result

    def build_transaction(
        self,
        params: ExecuteParams,
        *,
        from_addr: str,
        nonce: int,
        gas_limit: int,
        gas_params: dict,
        chain_id: int = 1,
    ) -> dict:
        calldata = "0x" + self.encode_calldata(params).hex()
        tx = {
            "type": 2,
            "chainId": int(chain_id),
            "from": from_addr,
            "to": self.contract_addr,
            "value": params.total_value_wei(),
            "data": calldata,
            "nonce": int(nonce),
            "gas": int(gas_limit),
        }
        tx.update(gas_params)
        return tx

    # ── submit (DOUBLE-GATED) ────────────────────────────────────────────────

    def submit(self, params: ExecuteParams, live_submit: bool) -> dict:
        if not live_submit:
            return {"submitted": False, "reason": "dry_run (no --live-submit)"}
        if os.environ.get("MULTILEG_I_UNDERSTAND_LIVE", "0") != "1":
            return {"submitted": False, "reason": "refused: set MULTILEG_I_UNDERSTAND_LIVE=1 to enable"}
        # Intentionally not wired to a relay/builder here. Live submission for a
        # new strategy must go through a reviewed bundle path with the operator's
        # explicit sign-off; this stub prevents accidental mainnet sends.
        raise NotImplementedError(
            "Live submit path is intentionally unwired in this scaffold. "
            "Wire a reviewed Flashbots/builder bundle here only after fork tests pass."
        )


# ─── CLI ─────────────────────────────────────────────────────────────────────

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Multi-leg Morpho/Native executor (dry-run by default).")
    p.add_argument("--contract", default=os.environ.get("MULTILEG_CONTRACT_ADDRESS", ZERO_ADDR))
    p.add_argument("--profit-receiver", default=os.environ.get("MULTILEG_PROFIT_RECEIVER", ZERO_ADDR))
    p.add_argument("--from", dest="from_addr", default=os.environ.get("MULTILEG_EXECUTOR_EOA", ZERO_ADDR))
    p.add_argument("--eth-price", type=float, default=float(os.environ.get("MULTILEG_ETH_PRICE", "3000")))
    p.add_argument("--min-profit-usdc", type=float, default=1.0)
    p.add_argument("--uni-slippage-bps", type=float, default=30.0)
    p.add_argument("--native-mode", choices=["offline", "live"], default="offline")
    p.add_argument("--rpc", default="", help="RPC url for simulation (else ETH_RPC_HTTP). Use anvil fork.")
    p.add_argument("--simulate", action="store_true", help="Run eth_call/gas estimate (needs RPC/fork).")
    p.add_argument("--encode-only", action="store_true",
                   help="Build + ABI-encode + round-trip decode params, no RPC. Safe self-check.")
    p.add_argument("--live-submit", action="store_true", help="(gated) attempt live submit; also needs env flag.")
    p.add_argument("--candidate-jsonl", default="",
                   help="Use a detector JSONL row instead of the offline demo candidate.")
    p.add_argument("--candidate-index", type=int, default=0,
                   help="0-based row index for --candidate-jsonl.")
    # which candidate to build from the offline detector (for demo/self-test)
    p.add_argument("--family", default="B", choices=["A", "B"])
    p.add_argument("--size", type=float, default=100_000.0)
    return p


def _demo_candidate(family: str, size: float, eth_price: float) -> Candidate:
    """Produce one offline candidate via the detector for executor self-test."""
    from optimizer.multileg_morpho_native_detector import (
        OfflineModel, build_adapters, MultiLegDetector, Valuation, GasModel,
    )
    import asyncio

    class _A:  # minimal args for build_adapters
        offline = True
        buy_edge_bps = 8.0
        sell_edge_bps = 8.0
        native_edge_bps = 12.0

    model = OfflineModel(eth_price=eth_price)
    adapters = build_adapters(_A(), model)
    det = MultiLegDetector(adapters, Valuation(eth_price), GasModel(eth_price_usdc=eth_price),
                           size_grid_usdc=[size])
    cands = asyncio.run(det.scan(families=(family,)))
    return cands[0]


def _candidate_from_row(row: dict) -> Candidate:
    legs: list[LegQuote] = []
    for leg_row in row.get("legs") or []:
        token_in = leg_row["in"]
        token_out = leg_row["out"]
        amount_in_raw = int(leg_row.get("amount_in_raw") or _raw_from_human(token_in, leg_row["amount_in"]))
        amount_out_raw = int(leg_row.get("amount_out_raw") or _raw_from_human(token_out, leg_row["amount_out"]))
        legs.append(
            LegQuote(
                venue=leg_row["venue"],
                token_in=token_in,
                token_out=token_out,
                amount_in_raw=amount_in_raw,
                amount_out_raw=amount_out_raw,
                source=leg_row.get("source", "diagnostic"),
                fetched_at=time.time(),
                call_target=leg_row.get("call_target") or (leg_row.get("extra") or {}).get("router"),
                approve_spender=leg_row.get("approve_spender") or (leg_row.get("extra") or {}).get("approval_spender"),
                calldata=leg_row.get("calldata"),
                value_wei=int(leg_row.get("value_wei") or 0),
                disabled_reason=leg_row.get("disabled_reason", ""),
                extra=leg_row.get("extra") or {},
            )
        )

    flash_token = row.get("flash_token") or (legs[0].token_in if legs else "USDC")
    working_capital_raw = int(
        row.get("working_capital_raw")
        or _raw_from_human(flash_token, row.get("working_capital_usdc", row.get("size_usdc", 0.0)))
    )
    return Candidate(
        family=row.get("family", "?"),
        variant=row.get("variant", "diagnostic-jsonl"),
        input_token=legs[0].token_in if legs else flash_token,
        size_label=str(row.get("size_label", row.get("size_usdc", ""))),
        size_usdc=float(row.get("size_usdc", 0.0)),
        legs=legs,
        working_capital_raw=working_capital_raw,
        flash_token=flash_token,
        gross_edge_usdc=float(row.get("gross_edge_usdc", 0.0)),
        gas_units=int(row.get("gas_units", 0)),
        gas_cost_usdc=float(row.get("gas_cost_usdc", 0.0)),
        priority_fee_usdc=float(row.get("priority_fee_usdc", 0.0)),
        base_fee_gwei=float(row.get("base_fee_gwei", 0.0) or 0.0),
        eth_price_usdc=float(row.get("eth_price_usdc", 0.0) or 0.0),
        gas_model_source=row.get("gas_model_source", ""),
        bribe_usdc=float(row.get("bribe_usdc", 0.0)),
        margin_usdc=float(row.get("margin_usdc", 0.0)),
        quote_age_ms=float(row.get("quote_age_ms", 0.0)),
        net_profit_usdc=float(row.get("net_profit_usdc", 0.0)),
        profit_basket_raw=row.get("profit_basket_raw") or {},
        profit_basket_usdc=row.get("profit_basket_usdc") or {},
        native_leg_present=bool(row.get("native_leg", any(lg.venue == "Native" for lg in legs))),
        native_leg_role=row.get("native_role", ""),
        native_notional_usdc=float(row.get("native_notional_usdc", 0.0)),
        native_share_bps=float(row.get("native_share_bps", 0.0)),
        graph_shape=row.get("graph_shape", ""),
        shape_id=row.get("shape_id", ""),
        stable_to_dai_shape=row.get("stable_to_dai_shape", ""),
        dai_to_weth_shape=row.get("dai_to_weth_shape", ""),
        native_outlet_shape=row.get("native_outlet_shape", ""),
        route_policy=row.get("route_policy", "shadow"),
        aggregator_count=int(row.get("aggregator_count", 0) or 0),
        estimated_quote_calls=int(row.get("estimated_quote_calls", 0) or 0),
        uses_psm=bool(row.get("uses_psm", False)),
        uses_univ3_buy=bool(row.get("uses_univ3_buy", False)),
        uses_aggregator_buy=bool(row.get("uses_aggregator_buy", False)),
        pruned_by_policy=bool(row.get("pruned_by_policy", False)),
        policy_reason=row.get("policy_reason", ""),
        executable=bool(row.get("executable", False)),
        rejected=bool(row.get("rejected", False)),
        reject_reason=row.get("reject_reason", ""),
    )


def load_candidate_jsonl(path: str, index: int) -> Candidate:
    if index < 0:
        raise ValueError("--candidate-index must be >= 0")
    with open(path) as f:
        for i, line in enumerate(f):
            if not line.strip():
                continue
            if i == index:
                return _candidate_from_row(json.loads(line))
    raise IndexError(f"candidate row {index} not found in {path}")


def _close_native_client(client) -> None:
    if client is None:
        return
    _run_async(client.close())


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    native_rfq_client = None
    if args.native_mode == "live":
        from feeds.native_rfq import NativeRFQClient
        native_rfq_client = NativeRFQClient()

    builders = default_builders(
        native_mode=args.native_mode,
        rfq_client=native_rfq_client,
        native_router=VENUES.get("NATIVE_ROUTER") or "0x000000000000000000000000000000000000dEaD",
        uni_slippage_bps=args.uni_slippage_bps,
    )
    ex = MultiLegExecutor(
        contract_addr=args.contract,
        builders=builders,
        eth_price_usdc=args.eth_price,
        min_profit_usdc=args.min_profit_usdc,
        rpc_url=args.rpc or None,
    )

    if args.candidate_jsonl:
        cand = load_candidate_jsonl(args.candidate_jsonl, args.candidate_index)
        logger.info("Loaded candidate: path=%s index=%d family=%s size=%s net=%.2f USDC route=%s",
                    args.candidate_jsonl, args.candidate_index, cand.family, cand.size_label,
                    cand.net_profit_usdc, cand.route_summary())
    else:
        cand = _demo_candidate(args.family, args.size, args.eth_price)
        logger.info("Demo candidate: family=%s size=%s net=%.2f USDC route=%s",
                    cand.family, cand.size_label, cand.net_profit_usdc, cand.route_summary())

    try:
        params = ex.build_params(cand, profit_receiver=args.profit_receiver)
    except NotExecutable as exc:
        logger.error("Cannot build executable params: %s", exc)
        _close_native_client(native_rfq_client)
        return 2
    except Exception:
        _close_native_client(native_rfq_client)
        raise

    calldata = ex.encode_calldata(params)
    logger.info("Encoded executeArb calldata: %d bytes, selector=0x%s",
                len(calldata), EXECUTE_ARB_SELECTOR.hex())
    logger.info("flashToken=%s flashAmount=%d steps=%d builderWei=%d maxBuilderWei=%d",
                params.flash_token, params.flash_amount, len(params.steps),
                params.builder_payment_wei, params.max_builder_payment_wei)
    logger.info("requiredTarget=%s baselineCheck=%s", params.required_target, params.check_use_start_balance)
    for i, s in enumerate(params.steps):
        logger.info("  step[%d] target=%s value=%d approve=%s->%s amt=%d cd=%dB",
                    i, s.target, s.value, s.approve_token, s.approve_spender,
                    s.approve_amount, len(s.call_data))

    try:
        if args.encode_only or not (args.simulate or args.live_submit):
            decoded = ex.decode_calldata(calldata)
            ptuple = decoded[0]  # abi_decode wraps the single params tuple
            ok = (ptuple[0].lower() == params.flash_token.lower()
                  and ptuple[1] == params.flash_amount
                  and len(ptuple[2]) == len(params.steps))
            logger.info("Round-trip decode OK=%s (flashToken+amount+stepCount match)", ok)
            logger.info("DRY-RUN/encode-only: no transaction simulated or sent.")
            return 0 if ok else 3

        if args.simulate:
            res = ex.simulate(params, from_addr=args.from_addr)
            logger.info("Simulation result: %s", res)

        sub = ex.submit(params, live_submit=args.live_submit)
        logger.info("Submit: %s", sub)
        return 0
    finally:
        _close_native_client(native_rfq_client)


if __name__ == "__main__":
    raise SystemExit(main())
