"""
callback_dry_run.py - One-shot Native/Uniswap callback simulation.

This script does not submit a transaction. It:
  1. Fetches a fresh Native orderbook snapshot.
  2. Initializes the three WETH/USDT Uniswap V3 pool states.
  3. Selects the best single-pool callback opportunity.
  4. Fetches a Native firm quote using the callback contract as taker.
  5. Builds NativeUniCallbackArb.executeCallbackArb calldata.
  6. Runs eth_call simulation and optionally Flashbots bundle simulation.

Run with the project environment:
  /Users/wangjiashu/quant_env/bin/python callback_dry_run.py --contract <callback_contract>

No mainnet transaction is broadcast by this script.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime
from typing import Optional, Tuple

from eth_account import Account
from web3 import Web3

from config.settings import (
    CALLBACK_ARBITRAGE_CONTRACT,
    CALLBACK_GAS_LIMIT,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    MAX_GAS_PRICE_GWEI,
    PRIVATE_KEY,
    PRIORITY_FEE_GWEI,
)
from executor.callback_trade_executor import (
    CALLBACK_ARB_ABI,
    MAX_SQRT_RATIO_MINUS_ONE,
    MIN_SQRT_RATIO_PLUS_ONE,
    _hex_to_bytes,
)
from feeds.native_rfq import NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.callback_opportunity_detector import CallbackOpportunityDetector
from optimizer.callback_profit_calculator import CallbackProfitCalculator, CallbackProfitResult

ARCHIVE_DIR = "archive"
logger = logging.getLogger(__name__)


def _setup_logging() -> str:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(ARCHIVE_DIR, f"callback_dry_run_{stamp}.log")

    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()

    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    root.addHandler(fh)

    latest = os.path.join(ARCHIVE_DIR, "callback_dry_run_latest.log")
    try:
        if os.path.islink(latest):
            os.remove(latest)
        os.symlink(os.path.abspath(log_path), latest)
    except OSError:
        pass
    return log_path


def _wallet_address() -> str:
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _token_sym(address: str) -> str:
    from config.settings import WETH_ADDRESS, USDT_ADDRESS, USDC_ADDRESS

    a = address.lower()
    if a == WETH_ADDRESS.lower():
        return "WETH"
    if a == USDT_ADDRESS.lower():
        return "USDT"
    if a == USDC_ADDRESS.lower():
        return "USDC"
    return address[:8] + "..."


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> Tuple[float, float]:
    """Return callback profit/bribe gas price plus ETH price.

    Transaction maxFeePerGas is still set separately as 2 * baseFee + priority.
    Profit, bribe, and minProfit sizing use a closer target-block cost estimate.
    """
    block = w3.eth.get_block("latest")
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee = 2 * base_fee + priority
    max_fee_gwei = max_fee / 1e9
    if max_fee_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={max_fee_gwei:.2f}gwei cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )
    gas_gwei = (base_fee * 1.05 + priority) / 1e9

    eth_usdt = uni.get_spot_price()
    if eth_usdt <= 0:
        raise ValueError("Uniswap spot price not available")
    return gas_gwei, eth_usdt


def _execution_params(pr: CallbackProfitResult, fq) -> tuple:
    sqrt_price_limit = MIN_SQRT_RATIO_PLUS_ONE if pr.zero_for_one else MAX_SQRT_RATIO_MINUS_ONE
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


def _build_calldata(w3: Web3, contract_addr: str, pr: CallbackProfitResult, fq) -> str:
    contract = w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=CALLBACK_ARB_ABI)
    return contract.encodeABI(fn_name="executeCallbackArb", args=[_execution_params(pr, fq)])


def _eth_call_simulate(
    w3: Web3,
    from_addr: str,
    contract_addr: str,
    pr: CallbackProfitResult,
    fq,
) -> dict:
    calldata = _build_calldata(w3, contract_addr, pr, fq)
    call_tx = {
        "from": Web3.to_checksum_address(from_addr),
        "to": Web3.to_checksum_address(contract_addr),
        "data": calldata,
        "value": fq.value + pr.coinbase_bribe_wei,
    }

    started = time.time()
    result = w3.eth.call(call_tx, "latest")
    elapsed_ms = (time.time() - started) * 1000

    gas_estimate = None
    try:
        gas_estimate = w3.eth.estimate_gas(call_tx)
    except Exception as e:
        logger.warning(f"eth_estimateGas failed after successful eth_call: {e}")

    return {
        "ok": True,
        "return": result.hex(),
        "elapsed_ms": elapsed_ms,
        "gas_estimate": gas_estimate,
        "calldata_bytes": (len(calldata) - 2) // 2,
    }


async def _run(args: argparse.Namespace) -> int:
    log_path = _setup_logging()
    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
    wallet = _wallet_address()
    contract_addr = args.contract or CALLBACK_ARBITRAGE_CONTRACT

    logger.info("=" * 72)
    logger.info("CALLBACK DRY RUN - no transaction will be submitted")
    logger.info(f"  wallet       : {wallet}")
    logger.info(f"  callback     : {contract_addr or '<missing>'}")
    logger.info(f"  simulate     : {args.simulate}")
    logger.info(f"  log          : {log_path}")
    logger.info("=" * 72)

    if not contract_addr or not Web3.is_address(contract_addr):
        logger.error(
            "Missing CALLBACK_ARBITRAGE_CONTRACT_ADDRESS. Deploy NativeUniCallbackArb "
            "to a fork/test target first, or pass --contract <address>."
        )
        return 2

    native = NativeRFQClient()
    uni = UniswapV3Monitor(ETH_RPC_HTTP, ETH_RPC_WS)

    try:
        logger.info("Fetching Native orderbook snapshot...")
        await native.update_orderbook()
        ob = native.orderbook
        if ob is None:
            logger.error("Native orderbook unavailable")
            return 3

        logger.info("Initializing Uniswap V3 WETH/USDT pool states...")
        await uni.initialize()
        logger.info(
            "Pool summary: "
            + " | ".join(f"{p['name']}=${p['price']:.2f}" for p in uni.pool_summary())
        )

        gas_gwei, eth_usdt = _gas_and_eth_price(w3, uni)
        gas_cost_quote = CallbackProfitCalculator.estimate_gas_cost_quote(gas_gwei, eth_usdt)
        logger.info(
            f"Gas estimate input: costGasPrice={gas_gwei:.2f} gwei "
            f"eth=${eth_usdt:.2f} callbackGas={CALLBACK_GAS_LIMIT} "
            f"cost≈${gas_cost_quote:.2f}"
        )

        detector = CallbackOpportunityDetector(native, uni)
        opp = detector.detect(gas_cost_quote)
        if opp is None:
            logger.info("No callback opportunity found in this snapshot.")
            return 0

        logger.info(
            f"[OPPORTUNITY] dir={opp.direction} pool={opp.pool_name} "
            f"size={opp.size_weth:.4f}W native={opp.native_vwap:.2f} "
            f"uni={opp.uni_vwap:.2f} spread={opp.spread_bps:.1f}bps "
            f"estNet={opp.estimated_profit_quote:.2f} quote"
        )

        calculator = CallbackProfitCalculator(native, uni)
        eval_result = await calculator.evaluate(opp, Web3.to_checksum_address(contract_addr), gas_gwei, eth_usdt)
        if eval_result is None:
            logger.warning("Firm quote / exact callback profit evaluation failed.")
            return 4

        pr, fq = eval_result
        logger.info(
            f"[FIRM_QUOTE] router={fq.router} "
            f"in={fq.amount_in_human:.6f} {_token_sym(fq.token_in)} "
            f"out={fq.amount_out_human:.6f} {_token_sym(fq.token_out)} "
            f"expiry={fq.expiry} value={fq.value}"
        )
        logger.info(
            f"[EXACT] dir={pr.direction} pool={pr.pool_name} "
            f"zeroForOne={pr.zero_for_one} amountSpecified={pr.amount_specified_raw} "
            f"gross={pr.gross_profit_quote:.2f} quote gas={pr.gas_cost_quote:.2f} "
            f"bribe={pr.coinbase_bribe_quote:.2f} "
            f"net={pr.net_profit_quote:.2f} profitable={pr.is_profitable}"
        )

        calldata = _build_calldata(w3, contract_addr, pr, fq)
        logger.info(f"[CALLDATA] bytes={(len(calldata)-2)//2} selector={calldata[:10]}")

        if args.simulate in ("none", "off"):
            logger.info("Simulation disabled by --simulate none.")
            return 0

        if args.simulate in ("eth-call", "both"):
            try:
                sim = _eth_call_simulate(w3, wallet, contract_addr, pr, fq)
                logger.info(
                    f"[ETH_CALL OK] gas_estimate={sim['gas_estimate']} "
                    f"elapsed={sim['elapsed_ms']:.0f}ms calldataBytes={sim['calldata_bytes']}"
                )
            except Exception as e:
                logger.warning(f"[ETH_CALL REVERT/ERROR] {e}")
                return 5

        if args.simulate in ("flashbots", "both"):
            from executor.callback_trade_executor import CallbackTradeExecutor

            executor = CallbackTradeExecutor()
            tx = executor.build_tx(pr, fq)
            raw_tx = executor._fb.sign_transaction(tx)
            try:
                result = await executor._fb.simulate_bundle_async([raw_tx])
                logger.info("[FLASHBOTS SIM OK]")
                logger.debug(json.dumps(result, default=str, indent=2))
            except Exception as e:
                logger.warning(f"[FLASHBOTS SIM ERROR] {e}")
                return 6

        return 0
    finally:
        await native.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="One-shot callback arbitrage dry-run")
    parser.add_argument(
        "--contract",
        default="",
        help="NativeUniCallbackArb address. Defaults to CALLBACK_ARBITRAGE_CONTRACT_ADDRESS.",
    )
    parser.add_argument(
        "--simulate",
        choices=["eth-call", "flashbots", "both", "none", "off"],
        default="eth-call",
        help="Simulation mode. Default: eth-call.",
    )
    args = parser.parse_args()

    try:
        code = asyncio.run(_run(args))
    except KeyboardInterrupt:
        code = 130
    raise SystemExit(code)


if __name__ == "__main__":
    main()
