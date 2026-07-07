"""
multileg_morpho_native_fork_replay.py
=====================================

Replay one strict Family A multi-leg route on a local mainnet fork:

    stable -> (DexAggregator / LitePSM bounded prefix) -> DAI
           -> (UniV3 / DexAggregator) -> WETH -> Native -> stable

This script is fork-only. It deploys (or uses) the MultiLegMorphoNativeArb
contract on an Anvil fork, generates a live-shadow candidate for that contract
as taker, fetches a Native firm quote, allowlists the exact step targets, funds a
small USDT loss buffer on the fork, and runs eth_call + gas estimation.

It does not sign or submit mainnet transactions and does not touch any live
tmux/watchdog process.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from web3 import Web3

from feeds.native_rfq import NativeRFQClient
from executor.multileg_morpho_native_executor import (
    ExecuteParams,
    MultiLegExecutor,
    default_builders,
    load_candidate_jsonl,
    _run_async,
)
from optimizer.multileg_morpho_native_detector import (
    TOKENS,
    Candidate,
    run as detector_run,
    write_diagnostics,
)


ZERO = "0x0000000000000000000000000000000000000000"
MORPHO_BLUE = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"

BASE_TARGETS = [
    "0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE",  # LI.FI Diamond
    "0xf6e72Db5454dd049d0788e411b06CfAF16853042",  # LitePSM USDC
    "0xE592427A0AEce92De3Edee1F18E0157C05861564",  # Uni V3 SwapRouter
    "0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45",  # Uni V3 Router02
    "0x000000000004444c5dc75cB358380D2e3dE08A90",  # Uni V4 PoolManager
    "0x111111125421cA6dc452d289314280a0f8842A65",  # 1inch v6
    "0x0000000000001fF3684f28c67538d4D072C22734",  # 0x AllowanceHolder
    "0x5E1f62Dac767b0491e3CE72469C217365D5B48cC",  # OKX DexAggregator
    "0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",  # OKX DexRouter
]

BASE_SPENDERS = [
    "0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE",
    "0xf6e72Db5454dd049d0788e411b06CfAF16853042",
    "0xE592427A0AEce92De3Edee1F18E0157C05861564",
    "0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45",
    "0x111111125421cA6dc452d289314280a0f8842A65",
    "0x0000000000001fF3684f28c67538d4D072C22734",
    "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",  # OKX token approve
]

USDT_FUNDERS = [
    "0xF977814e90dA44bFA03b6295A0616a897441aceC",
    "0x5754284f345afc66a98fbb0a0afe71e0f007b949",
]

ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "", "type": "uint256"}],
        "type": "function",
    },
    {
        "constant": False,
        "inputs": [{"name": "_to", "type": "address"}, {"name": "_value", "type": "uint256"}],
        "name": "transfer",
        "outputs": [{"name": "", "type": "bool"}],
        "type": "function",
    },
]


@dataclass
class ReplayResult:
    ok: bool
    route: str
    contract: str
    owner: str
    candidate_jsonl: str
    native_target: str
    flash_amount_raw: int
    prefund_usdt_raw: int
    relaxed_balance_check: bool
    calldata_bytes: int
    gas_estimate: int | None
    revert: str
    step_targets: list[str]


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _artifact() -> dict[str, Any]:
    path = _project_root() / "contracts/out/MultiLegMorphoNativeArb.sol/MultiLegMorphoNativeArb.json"
    if not path.exists():
        raise FileNotFoundError(f"missing compiled artifact: {path}; run forge build first")
    return json.loads(path.read_text())


def _checksum(w3: Web3, address: str) -> str:
    return w3.to_checksum_address(address)


def _send(w3: Web3, fn, sender: str):
    tx_hash = fn.transact({"from": sender})
    return w3.eth.wait_for_transaction_receipt(tx_hash)


def deploy_contract(w3: Web3, owner: str) -> str:
    artifact = _artifact()
    contract = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"]["object"])
    tx_hash = contract.constructor(MORPHO_BLUE).transact({"from": owner})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    return receipt.contractAddress


def contract_at(w3: Web3, address: str):
    artifact = _artifact()
    return w3.eth.contract(address=_checksum(w3, address), abi=artifact["abi"])


def core_tokens() -> list[str]:
    return [TOKENS[s]["address"] for s in ("USDC", "USDT", "DAI", "WETH")]


def seed_allowlists(w3: Web3, arb, owner: str, params: ExecuteParams | None = None) -> None:
    _send(w3, arb.functions.setAllowedTokens(core_tokens(), True), owner)
    targets = list(BASE_TARGETS)
    spenders = list(BASE_SPENDERS)
    if params is not None:
        for step in params.steps:
            if step.target and step.target != ZERO:
                targets.append(step.target)
            if step.approve_spender and step.approve_spender != ZERO:
                spenders.append(step.approve_spender)
            if step.approve_token and step.approve_token != ZERO and step.approve_token not in core_tokens():
                _send(w3, arb.functions.setAllowedToken(step.approve_token, True), owner)
    _send(w3, arb.functions.setAllowedTargets(_dedupe_checksum(w3, targets), True), owner)
    _send(w3, arb.functions.setAllowedSpenders(_dedupe_checksum(w3, spenders), True), owner)


def _dedupe_checksum(w3: Web3, addresses: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for addr in addresses:
        if not addr or addr == ZERO:
            continue
        c = _checksum(w3, addr)
        key = c.lower()
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def fund_usdt_buffer(w3: Web3, contract_addr: str, amount_raw: int) -> str:
    if amount_raw <= 0:
        return ""
    usdt = w3.eth.contract(address=_checksum(w3, TOKENS["USDT"]["address"]), abi=ERC20_ABI)
    for funder in USDT_FUNDERS:
        sender = _checksum(w3, funder)
        if usdt.functions.balanceOf(sender).call() < amount_raw:
            continue
        w3.provider.make_request("anvil_setBalance", [sender, hex(10**20)])
        w3.provider.make_request("anvil_impersonateAccount", [sender])
        try:
            tx_hash = usdt.functions.transfer(_checksum(w3, contract_addr), amount_raw).transact({"from": sender})
            w3.eth.wait_for_transaction_receipt(tx_hash)
            return sender
        finally:
            w3.provider.make_request("anvil_stopImpersonatingAccount", [sender])
    raise RuntimeError("no configured USDT funder had enough balance on the fork")


def is_replayable_family_a(candidate: Candidate) -> bool:
    if candidate.rejected or not candidate.executable or candidate.family != "A":
        return False
    if candidate.input_token not in ("USDC", "USDT") or len(candidate.legs) < 3:
        if len(candidate.legs) != 2:
            return False
    if candidate.legs[0].token_in != candidate.input_token:
        return False
    for prev, nxt in zip(candidate.legs, candidate.legs[1:]):
        if prev.token_out != nxt.token_in:
            return False

    if candidate.shape_id == f"A.{candidate.input_token}.AGG_WETH.NATIVE_{candidate.input_token}":
        buy = candidate.legs[0]
        native = candidate.legs[1]
        return (
            buy.venue == "DexAggregator"
            and buy.token_in == candidate.input_token
            and buy.token_out == "WETH"
            and native.venue == "Native"
            and native.token_in == "WETH"
            and native.token_out == candidate.input_token
        )

    prefix = candidate.legs[:-2]
    buy = candidate.legs[-2]
    native = candidate.legs[-1]
    if not prefix or any(leg.venue not in {"DexAggregator", "LitePSM"} for leg in prefix):
        return False
    if buy.venue not in {"UniV3", "DexAggregator"} or buy.token_in != "DAI" or buy.token_out != "WETH":
        return False
    if native.venue != "Native" or native.token_in != "WETH" or native.token_out != candidate.input_token:
        return False
    return True


def is_replayable_native_anchored(candidate: Candidate) -> bool:
    if candidate.rejected or not candidate.executable or candidate.family != "AN":
        return False
    if candidate.flash_token not in ("USDT", "USDC") or len(candidate.legs) != 2:
        return False
    buy, native = candidate.legs
    return (
        buy.venue == "DexAggregator"
        and buy.token_in == candidate.flash_token
        and buy.token_out == "WETH"
        and native.venue == "Native"
        and native.token_in == "WETH"
        and native.token_out == candidate.flash_token
        and bool(native.calldata)
        and bool(native.call_target)
    )


def is_replayable_native_first(candidate: Candidate) -> bool:
    if candidate.rejected or not candidate.executable or candidate.family not in {"NW", "NU"}:
        return False
    if len(candidate.legs) != 2:
        return False
    native, agg = candidate.legs
    if native.venue != "Native" or agg.venue != "DexAggregator":
        return False
    if not native.calldata or not native.call_target or not agg.calldata or not agg.call_target:
        return False
    if candidate.family == "NW":
        return (
            candidate.flash_token == "WETH"
            and native.token_in == "WETH"
            and native.token_out == "USDC"
            and agg.token_in == "USDC"
            and agg.token_out == "WETH"
        )
    return (
        candidate.flash_token == "USDC"
        and native.token_in == "USDC"
        and native.token_out == "WETH"
        and agg.token_in == "WETH"
        and agg.token_out == "USDC"
    )


def is_replayable_multileg_candidate(candidate: Candidate) -> bool:
    return (
        is_replayable_family_a(candidate)
        or is_replayable_native_anchored(candidate)
        or is_replayable_native_first(candidate)
    )


async def generate_candidate(args, contract_addr: str) -> tuple[Candidate, str, str]:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_jsonl = args.out_jsonl or f"diagnostics/multileg_fork_replay_candidate_{stamp}.jsonl"
    out_csv = args.out_csv or f"diagnostics/multileg_fork_replay_candidate_{stamp}.csv"
    det_args = SimpleNamespace(
        offline=False,
        families=args.families,
        size_grid=args.size_grid,
        eth_price=args.eth_price,
        gas_units=args.gas_units,
        base_fee_gwei=args.base_fee_gwei,
        priority_fee_gwei=args.priority_fee_gwei,
        bribe_share=0.0,
        min_net_usdc=-1_000_000.0,
        anchored_margin_usdc=args.anchored_margin_usdc,
        min_native_notional_usdc=0.0,
        min_native_share_bps=0.0,
        quote_max_age_ms=args.quote_max_age_ms,
        taker=contract_addr,
        rpc=args.rpc,
        buy_edge_bps=8.0,
        sell_edge_bps=8.0,
        native_edge_bps=12.0,
        family_a_input_tokens=getattr(args, "family_a_input_tokens", ""),
        route_policy=getattr(args, "route_policy", "shadow"),
        hot_shapes=getattr(args, "hot_shapes", ""),
        max_quote_calls=getattr(args, "max_quote_calls", 0),
        max_aggregator_legs=getattr(args, "max_aggregator_legs", -1),
        enable_native=True,
        enable_psm=True,
        enable_univ3=True,
        enable_aggregator=True,
        agg_providers=args.agg_providers,
        agg_slippage_bps=args.agg_slippage_bps,
        agg_floor_buffer_bps=getattr(args, "agg_floor_buffer_bps", 0),
        univ3_fees=args.univ3_fees,
        native_quote_symbol=getattr(args, "native_quote_symbol", "USDT"),
        out_csv=out_csv,
        out_jsonl=out_jsonl,
        quiet=True,
    )
    candidates = await detector_run(det_args)
    write_diagnostics(candidates, out_csv, out_jsonl)
    usable = [
        c for c in candidates
        if is_replayable_multileg_candidate(c)
    ]
    if not usable:
        reasons = "; ".join(f"{c.route_summary()} rejected={c.rejected} reason={c.reject_reason}" for c in candidates[:4])
        raise RuntimeError(f"no executable multi-leg replay candidate: {reasons}")
    usable.sort(key=lambda c: c.net_profit_usdc, reverse=True)
    return usable[0], out_jsonl, out_csv


def build_execute_params(args, contract_addr: str, candidate: Candidate) -> tuple[ExecuteParams, MultiLegExecutor]:
    native_client = NativeRFQClient()
    try:
        builders = default_builders(
            native_mode="live",
            rfq_client=native_client,
            uni_slippage_bps=args.uni_slippage_bps,
        )
        executor = MultiLegExecutor(
            contract_addr=contract_addr,
            builders=builders,
            eth_price_usdc=args.eth_price,
            min_profit_usdc=args.min_profit_usdc,
            rpc_url=args.rpc,
        )
        params = executor.build_params(candidate, profit_receiver=args.profit_receiver)
    finally:
        _run_async(native_client.close())
    return params, executor


def relax_balance_check(params: ExecuteParams, profit_receiver: str) -> None:
    params.check_tokens = []
    params.check_min_final = []
    params.check_min_profit_delta = []
    params.check_use_start_balance = False
    params.sweep_tokens = core_tokens()
    params.profit_receiver = profit_receiver
    params.builder_payment_wei = 0
    params.max_builder_payment_wei = 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fork-replay one complex multi-leg Morpho + Native route.")
    p.add_argument("--rpc", default=os.environ.get("MULTILEG_FORK_RPC", "http://127.0.0.1:8545"))
    p.add_argument("--contract", default="", help="Existing fork-deployed MultiLeg contract. Deploys if omitted.")
    p.add_argument("--owner", default="", help="Unlocked fork account. Defaults to eth_accounts[0].")
    p.add_argument("--profit-receiver", default="", help="Defaults to owner.")
    p.add_argument("--candidate-jsonl", default="", help="Existing detector JSONL. If omitted, generates one.")
    p.add_argument("--candidate-index", type=int, default=0)
    p.add_argument("--out-jsonl", default="")
    p.add_argument("--out-csv", default="")
    p.add_argument("--summary-json", default="")
    p.add_argument("--size-grid", default="1000")
    p.add_argument("--families", default=os.environ.get("MULTILEG_FAMILIES", "A"),
                   help="Detector families to generate when --candidate-jsonl is omitted, e.g. A or AN.")
    p.add_argument("--anchored-margin-usdc", type=float,
                   default=float(os.environ.get("MULTILEG_ANCHORED_MARGIN_USDC", "5")),
                   help="Native-anchored post-bribe safety margin passed to detector.")
    p.add_argument("--family-a-input-tokens", default=os.environ.get("MULTILEG_FAMILY_A_INPUT_TOKENS", ""),
                   help="Optional comma list passed to detector, e.g. USDT,USDC.")
    p.add_argument("--route-policy", choices=("shadow", "hot"), default=os.environ.get("MULTILEG_ROUTE_POLICY", "shadow"),
                   help="Detector route policy when generating a replay candidate.")
    p.add_argument("--hot-shapes", default=os.environ.get("MULTILEG_HOT_SHAPES", ""),
                   help="Comma list of shape_id values allowed when --route-policy hot.")
    p.add_argument("--max-quote-calls", type=int, default=int(os.environ.get("MULTILEG_MAX_QUOTE_CALLS", "0")),
                   help="Detector quote-call cap when generating a replay candidate; 0 disables.")
    p.add_argument("--max-aggregator-legs", type=int, default=int(os.environ.get("MULTILEG_MAX_AGGREGATOR_LEGS", "-1")),
                   help="Detector aggregator-leg cap when generating a replay candidate; -1 disables.")
    p.add_argument("--quote-max-age-ms", type=float, default=10_000.0)
    p.add_argument("--eth-price", type=float, default=float(os.environ.get("MULTILEG_ETH_PRICE", "3000")))
    p.add_argument("--gas-units", type=int, default=1_500_000)
    p.add_argument("--base-fee-gwei", type=float, default=5.0)
    p.add_argument("--priority-fee-gwei", type=float, default=0.0)
    p.add_argument("--agg-providers", default=os.environ.get("MULTILEG_AGG_PROVIDERS", "1inch,0x,okx"))
    p.add_argument("--agg-slippage-bps", type=int, default=int(os.environ.get("MULTILEG_AGG_SLIPPAGE_BPS", "0")))
    p.add_argument("--agg-floor-buffer-bps", type=int,
                   default=int(os.environ.get("MULTILEG_OKX_FLOOR_BUFFER_BPS", "0")))
    p.add_argument("--native-quote-symbol", default=os.environ.get("MULTILEG_NATIVE_QUOTE_SYMBOL", "USDT"))
    p.add_argument("--univ3-fees", default="500,3000,10000")
    p.add_argument("--uni-slippage-bps", type=float, default=0.0,
                   help="Default 0 for replay because Native consumes the quoted UniV3 WETH amount.")
    p.add_argument("--min-profit-usdc", type=float, default=0.0)
    p.add_argument("--prefund-usdt", type=float, default=100.0,
                   help="USDT buffer funded to the fork contract so negative markets can still repay flash.")
    p.add_argument("--strict-balance-check", action="store_true",
                   help="Keep normal profit/baseline checks. Usually fails in negative shadow markets.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    w3 = Web3(Web3.HTTPProvider(args.rpc))
    if not w3.is_connected():
        raise SystemExit(f"cannot connect to fork RPC: {args.rpc}")

    owner = _checksum(w3, args.owner or w3.eth.accounts[0])
    profit_receiver = _checksum(w3, args.profit_receiver or owner)
    args.profit_receiver = profit_receiver

    contract_addr = args.contract or deploy_contract(w3, owner)
    contract_addr = _checksum(w3, contract_addr)
    arb = contract_at(w3, contract_addr)
    seed_allowlists(w3, arb, owner)

    if args.candidate_jsonl:
        candidate = load_candidate_jsonl(args.candidate_jsonl, args.candidate_index)
        candidate_jsonl = args.candidate_jsonl
    else:
        candidate, candidate_jsonl, _ = asyncio.run(generate_candidate(args, contract_addr))

    params, executor = build_execute_params(args, contract_addr, candidate)
    seed_allowlists(w3, arb, owner, params=params)

    prefund_raw = int(args.prefund_usdt * 10 ** TOKENS["USDT"]["decimals"])
    funder = fund_usdt_buffer(w3, contract_addr, prefund_raw)

    if not args.strict_balance_check:
        relax_balance_check(params, profit_receiver)

    sim = executor.simulate(params, from_addr=owner)
    result = ReplayResult(
        ok=bool(sim.get("ok")),
        route=candidate.route_summary(),
        contract=contract_addr,
        owner=owner,
        candidate_jsonl=candidate_jsonl,
        native_target=params.required_target,
        flash_amount_raw=params.flash_amount,
        prefund_usdt_raw=prefund_raw,
        relaxed_balance_check=not args.strict_balance_check,
        calldata_bytes=int(sim.get("calldata_bytes", 0)),
        gas_estimate=sim.get("gas_estimate"),
        revert=sim.get("revert", ""),
        step_targets=[s.target for s in params.steps],
    )

    if args.summary_json:
        Path(args.summary_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary_json).write_text(json.dumps(asdict(result), indent=2) + "\n")

    print(json.dumps({**asdict(result), "funder": funder}, indent=2))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
