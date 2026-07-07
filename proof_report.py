"""
proof_report.py - Generate a local quote-comparison proof report.

This script does not execute trades. It:
  1. Finds or accepts a WETH trade size/direction.
  2. Fetches a Native firm quote.
  3. Calls the Uniswap V3 QuoterV2 via eth_call for each allocated pool.
  4. Computes comparison/profit fields.
  5. Hashes the result and writes a JSON report under reports/.

Usage:
  python proof_report.py
  python proof_report.py --direction buy_native_sell_uni --size-weth 1
  python proof_report.py --direction buy_uni_sell_native --size-weth 1 --out reports/demo.json
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from eth_account import Account
from eth_abi import encode
from web3 import Web3

from config.settings import (
    AAVE_FLASH_PREMIUM_BPS,
    ARBITRAGE_CONTRACT,
    ETH_RPC_HTTP,
    ETH_RPC_WS,
    GAS_LIMIT,
    TOTAL_GAS_LIMIT,
    MAX_GAS_PRICE_GWEI,
    ORDERBOOK_POLL_INTERVAL,
    PRIVATE_KEY,
    PRIORITY_FEE_GWEI,
    QUOTE_PROOF_CONTRACT,
    UNISWAP_POOLS,
    UNISWAP_QUOTER_V2,
    USDT_ADDRESS,
    USDT_DECIMALS,
    WETH_ADDRESS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import UniswapV3Monitor
from optimizer.mev_calculator import MEVCalculator, ProfitResult
from optimizer.opportunity_detector import OpportunityDetector


logger = logging.getLogger(__name__)

REPORT_DIR = Path("reports")
DIR_BUY_NATIVE_SELL_UNI = "buy_native_sell_uni"
DIR_BUY_UNI_SELL_NATIVE = "buy_uni_sell_native"
RPC_MAX_RETRIES = 6
RPC_BACKOFF_BASE_SECONDS = 1.5

QUOTER_V2_ABI = [
    {
        "name": "quoteExactInputSingle",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {
                "name": "params",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            }
        ],
        "outputs": [
            {"name": "amountOut", "type": "uint256"},
            {"name": "sqrtPriceX96After", "type": "uint160"},
            {"name": "initializedTicksCrossed", "type": "uint32"},
            {"name": "gasEstimate", "type": "uint256"},
        ],
    },
    {
        "name": "quoteExactOutputSingle",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {
                "name": "params",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "amount", "type": "uint256"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            }
        ],
        "outputs": [
            {"name": "amountIn", "type": "uint256"},
            {"name": "sqrtPriceX96After", "type": "uint160"},
            {"name": "initializedTicksCrossed", "type": "uint32"},
            {"name": "gasEstimate", "type": "uint256"},
        ],
    },
]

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
        "outputs": [
            {
                "name": "result",
                "type": "tuple",
                "components": [
                    {"name": "direction", "type": "uint8"},
                    {"name": "nativeAmountIn", "type": "uint256"},
                    {"name": "nativeAmountOut", "type": "uint256"},
                    {"name": "uniAmountIn", "type": "uint256"},
                    {"name": "uniAmountOut", "type": "uint256"},
                    {"name": "grossProfitUsdt", "type": "int256"},
                    {"name": "resultHash", "type": "bytes32"},
                ],
            }
        ],
    },
    {
        "anonymous": False,
        "name": "QuoteCompared",
        "type": "event",
        "inputs": [
            {"indexed": True, "name": "direction", "type": "uint8"},
            {"indexed": True, "name": "nativeTokenIn", "type": "address"},
            {"indexed": True, "name": "nativeTokenOut", "type": "address"},
            {"indexed": False, "name": "nativeAmountIn", "type": "uint256"},
            {"indexed": False, "name": "nativeAmountOut", "type": "uint256"},
            {"indexed": False, "name": "uniAmountIn", "type": "uint256"},
            {"indexed": False, "name": "uniAmountOut", "type": "uint256"},
            {"indexed": False, "name": "grossProfitUsdt", "type": "int256"},
            {"indexed": False, "name": "quoteIdHash", "type": "bytes32"},
            {"indexed": False, "name": "calldataHash", "type": "bytes32"},
            {"indexed": False, "name": "resultHash", "type": "bytes32"},
        ],
    },
]


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Write a Native-vs-Uniswap quote proof report to JSON."
    )
    parser.add_argument(
        "--direction",
        choices=[DIR_BUY_NATIVE_SELL_UNI, DIR_BUY_UNI_SELL_NATIVE],
        help="Force a direction. If omitted, the detector tries to find one.",
    )
    parser.add_argument(
        "--size-weth",
        type=float,
        help="Force WETH size. Required when --direction is provided.",
    )
    parser.add_argument(
        "--taker",
        help="Native firm-quote from_address. Defaults to ARBITRAGE_CONTRACT_ADDRESS, then wallet.",
    )
    parser.add_argument(
        "--out",
        help=(
            "Output JSON path. Defaults to reports/proof_report_<timestamp>.json. "
            "Only valid for one-shot forced reports."
        ),
    )
    parser.add_argument(
        "--emit-onchain",
        action="store_true",
        help="After writing the JSON report, send QuoteProof.proveQuote() and record the event.",
    )
    return parser.parse_args()


def _default_taker(arg_taker: Optional[str]) -> str:
    if arg_taker:
        return Web3.to_checksum_address(arg_taker)
    if ARBITRAGE_CONTRACT and Web3.is_address(ARBITRAGE_CONTRACT):
        return Web3.to_checksum_address(ARBITRAGE_CONTRACT)
    key = PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    return Account.from_key(key).address


def _rpc_call(label: str, fn):
    last_error = None
    for attempt in range(RPC_MAX_RETRIES):
        try:
            return fn()
        except Exception as exc:
            last_error = exc
            message = str(exc).lower()
            is_rate_limited = "429" in message or "too many requests" in message
            if not is_rate_limited or attempt == RPC_MAX_RETRIES - 1:
                raise
            sleep_s = RPC_BACKOFF_BASE_SECONDS * (2 ** attempt)
            logger.warning(
                "RPC rate limited during %s; retrying in %.1fs (%d/%d)",
                label,
                sleep_s,
                attempt + 1,
                RPC_MAX_RETRIES,
            )
            time.sleep(sleep_s)
    raise last_error


def _gas_and_eth_price(w3: Web3, uni: UniswapV3Monitor) -> Tuple[float, float, float]:
    block = _rpc_call("get latest block", lambda: w3.eth.get_block("latest"))
    base_fee = block["baseFeePerGas"]
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee = 2 * base_fee + priority
    gas_gwei = max_fee / 1e9
    if gas_gwei > float(MAX_GAS_PRICE_GWEI):
        raise ValueError(
            f"gas cap exceeded: maxFee={gas_gwei:.2f}gwei "
            f"cap={float(MAX_GAS_PRICE_GWEI):.2f}gwei"
        )

    eth_usdt = uni.get_spot_price()
    if eth_usdt <= 0:
        raise ValueError("Uniswap spot price unavailable")

    gas_cost_usdt = MEVCalculator.estimate_gas_cost_usdt(gas_gwei, eth_usdt)
    return gas_gwei, eth_usdt, gas_cost_usdt


def _pool_amounts_from_alloc(alloc_detail: Dict, normalize_to: int) -> List[int]:
    pool_names = [p["name"] for p in UNISWAP_POOLS]
    amounts = [int(alloc_detail.get(name, {}).get("weth_raw", 0)) for name in pool_names]
    diff = normalize_to - sum(amounts)
    if diff != 0 and any(a > 0 for a in amounts):
        largest = amounts.index(max(amounts))
        amounts[largest] += diff
    return amounts


def _human(raw: int, decimals: int) -> float:
    return raw / (10 ** decimals)


def _quote_id(fq: FirmQuote) -> str:
    orders = fq.raw.get("orders", [])
    if not orders:
        return ""
    return str(orders[0].get("quoteId", ""))


def _keccak_text(value: str) -> str:
    return Web3.keccak(text=value).hex()


def _keccak_hex(value: str) -> str:
    return Web3.keccak(hexstr=value or "0x").hex()


def _signed_profit_raw(direction: str, fq: FirmQuote, uni_in_raw: int, uni_out_raw: int) -> int:
    if direction == DIR_BUY_NATIVE_SELL_UNI:
        return int(uni_out_raw) - int(fq.amount_in_raw)
    if direction == DIR_BUY_UNI_SELL_NATIVE:
        return int(fq.amount_out_raw) - int(uni_in_raw)
    raise ValueError(f"Unknown direction: {direction!r}")


def _flash_principal_raw(direction: str, fq: FirmQuote, uni_in_raw: int) -> int:
    if direction == DIR_BUY_NATIVE_SELL_UNI:
        return fq.amount_in_raw
    if direction == DIR_BUY_UNI_SELL_NATIVE:
        return uni_in_raw
    raise ValueError(f"Unknown direction: {direction!r}")


def quote_uniswap_onchain(
    w3: Web3,
    direction: str,
    pool_amounts: List[int],
) -> Dict:
    quoter = w3.eth.contract(
        address=Web3.to_checksum_address(UNISWAP_QUOTER_V2),
        abi=QUOTER_V2_ABI,
    )

    pool_reports = []
    total_uni_in_raw = 0
    total_uni_out_raw = 0
    total_gas_estimate = 0

    for cfg, weth_amount_raw in zip(UNISWAP_POOLS, pool_amounts):
        fee = int(cfg["fee"])
        name = cfg["name"]

        if weth_amount_raw <= 0:
            pool_reports.append(
                {
                    "poolName": name,
                    "fee": fee,
                    "wethAmountRaw": 0,
                    "wethAmount": 0,
                    "amountInRaw": 0,
                    "amountOutRaw": 0,
                    "gasEstimate": 0,
                    "sqrtPriceX96After": "0",
                    "initializedTicksCrossed": 0,
                }
            )
            continue

        if direction == DIR_BUY_NATIVE_SELL_UNI:
            params = (WETH_ADDRESS, USDT_ADDRESS, int(weth_amount_raw), fee, 0)
            amount_out, sqrt_after, ticks_crossed, gas_estimate = (
                _rpc_call(
                    f"quoteExactInputSingle {name}",
                    lambda: quoter.functions.quoteExactInputSingle(params).call(),
                )
            )
            amount_in = int(weth_amount_raw)
            total_uni_in_raw += amount_in
            total_uni_out_raw += int(amount_out)

        elif direction == DIR_BUY_UNI_SELL_NATIVE:
            params = (USDT_ADDRESS, WETH_ADDRESS, int(weth_amount_raw), fee, 0)
            amount_in, sqrt_after, ticks_crossed, gas_estimate = (
                _rpc_call(
                    f"quoteExactOutputSingle {name}",
                    lambda: quoter.functions.quoteExactOutputSingle(params).call(),
                )
            )
            amount_out = int(weth_amount_raw)
            total_uni_in_raw += int(amount_in)
            total_uni_out_raw += amount_out

        else:
            raise ValueError(f"Unknown direction: {direction!r}")

        total_gas_estimate += int(gas_estimate)
        pool_reports.append(
            {
                "poolName": name,
                "fee": fee,
                "wethAmountRaw": int(weth_amount_raw),
                "wethAmount": _human(int(weth_amount_raw), WETH_DECIMALS),
                "amountInRaw": int(amount_in),
                "amountOutRaw": int(amount_out),
                "gasEstimate": int(gas_estimate),
                "sqrtPriceX96After": str(sqrt_after),
                "initializedTicksCrossed": int(ticks_crossed),
            }
        )

    return {
        "quoter": Web3.to_checksum_address(UNISWAP_QUOTER_V2),
        "poolAmountsRaw": [int(x) for x in pool_amounts],
        "pools": pool_reports,
        "totalAmountInRaw": total_uni_in_raw,
        "totalAmountOutRaw": total_uni_out_raw,
        "totalGasEstimate": total_gas_estimate,
    }


def build_report(
    w3: Web3,
    direction: str,
    requested_size_weth: float,
    profit_result: ProfitResult,
    firm_quote: FirmQuote,
    gas_gwei: float,
    eth_price_usdt: float,
    gas_cost_usdt: float,
) -> Dict:
    normalize_to = (
        firm_quote.amount_out_raw
        if direction == DIR_BUY_NATIVE_SELL_UNI
        else firm_quote.amount_in_raw
    )
    pool_amounts = _pool_amounts_from_alloc(profit_result.uni_alloc_detail, normalize_to)
    uni_quote = quote_uniswap_onchain(w3, direction, pool_amounts)

    uni_in_raw = int(uni_quote["totalAmountInRaw"])
    uni_out_raw = int(uni_quote["totalAmountOutRaw"])
    gross_profit_raw = _signed_profit_raw(direction, firm_quote, uni_in_raw, uni_out_raw)
    flash_principal_raw = _flash_principal_raw(direction, firm_quote, uni_in_raw)
    flash_premium_raw = flash_principal_raw * AAVE_FLASH_PREMIUM_BPS // 10_000
    net_before_gas_raw = gross_profit_raw - flash_premium_raw

    if direction == DIR_BUY_NATIVE_SELL_UNI:
        native_price = firm_quote.amount_in_human / firm_quote.amount_out_human
        uni_price = _human(uni_out_raw, USDT_DECIMALS) / _human(uni_in_raw, WETH_DECIMALS)
    else:
        native_price = firm_quote.amount_out_human / firm_quote.amount_in_human
        uni_price = _human(uni_in_raw, USDT_DECIMALS) / _human(uni_out_raw, WETH_DECIMALS)

    mid = (native_price + uni_price) / 2 if native_price + uni_price > 0 else 1
    spread_bps = abs(native_price - uni_price) / mid * 10_000

    quote_id = _quote_id(firm_quote)
    quote_id_hash = _keccak_text(quote_id)
    calldata_hash = _keccak_hex(firm_quote.calldata)
    direction_code = 0 if direction == DIR_BUY_NATIVE_SELL_UNI else 1

    hash_types = [
        "uint256",
        "uint8",
        "address",
        "address",
        "uint256",
        "uint256",
        "uint256",
        "uint256",
        "int256",
        "bytes32",
        "bytes32",
    ]
    hash_values = [
        int(w3.eth.chain_id),
        direction_code,
        Web3.to_checksum_address(firm_quote.token_in),
        Web3.to_checksum_address(firm_quote.token_out),
        int(firm_quote.amount_in_raw),
        int(firm_quote.amount_out_raw),
        uni_in_raw,
        uni_out_raw,
        int(gross_profit_raw),
        quote_id_hash,
        calldata_hash,
    ]
    hash_values_for_keccak = [
        *hash_values[:-2],
        bytes.fromhex(quote_id_hash.removeprefix("0x")),
        bytes.fromhex(calldata_hash.removeprefix("0x")),
    ]
    result_hash = Web3.keccak(encode(hash_types, hash_values_for_keccak)).hex()

    now = datetime.now(timezone.utc).isoformat()
    return {
        "metadata": {
            "generatedAt": now,
            "chainId": int(w3.eth.chain_id),
            "reportType": "native_firm_quote_vs_uniswap_v3_quoter",
            "note": "Uniswap quote is from QuoterV2 eth_call, split by poolAmounts.",
        },
        "opportunity": {
            "direction": direction,
            "directionCode": direction_code,
            "requestedSizeWeth": requested_size_weth,
            "calculatorNetProfitUsdt": profit_result.net_profit_usdt,
            "calculatorGrossProfitUsdt": profit_result.gross_profit_usdt,
        },
        "nativeQuote": {
            "tokenIn": Web3.to_checksum_address(firm_quote.token_in),
            "tokenOut": Web3.to_checksum_address(firm_quote.token_out),
            "amountInRaw": int(firm_quote.amount_in_raw),
            "amountOutRaw": int(firm_quote.amount_out_raw),
            "amountIn": firm_quote.amount_in_human,
            "amountOut": firm_quote.amount_out_human,
            "effectivePriceUsdtPerWeth": native_price,
            "router": Web3.to_checksum_address(firm_quote.router),
            "valueWei": int(firm_quote.value),
            "expiry": int(firm_quote.expiry),
            "quoteId": quote_id,
            "quoteIdHash": quote_id_hash,
            "calldataHash": calldata_hash,
            "source": firm_quote.raw.get("source"),
            "routerVersion": firm_quote.raw.get("router_version"),
            "gasCostUsd": firm_quote.raw.get("gasCostUsd"),
        },
        "uniswapQuote": {
            **uni_quote,
            "totalAmountIn": (
                _human(uni_in_raw, WETH_DECIMALS)
                if direction == DIR_BUY_NATIVE_SELL_UNI
                else _human(uni_in_raw, USDT_DECIMALS)
            ),
            "totalAmountOut": (
                _human(uni_out_raw, USDT_DECIMALS)
                if direction == DIR_BUY_NATIVE_SELL_UNI
                else _human(uni_out_raw, WETH_DECIMALS)
            ),
            "effectivePriceUsdtPerWeth": uni_price,
        },
        "comparison": {
            "nativePriceUsdtPerWeth": native_price,
            "uniswapPriceUsdtPerWeth": uni_price,
            "spreadBps": spread_bps,
            "grossProfitUsdtRaw": gross_profit_raw,
            "grossProfitUsdt": _human(gross_profit_raw, USDT_DECIMALS),
            "flashLoanPrincipalUsdtRaw": flash_principal_raw,
            "flashLoanPrincipalUsdt": _human(flash_principal_raw, USDT_DECIMALS),
            "flashPremiumBps": AAVE_FLASH_PREMIUM_BPS,
            "flashPremiumUsdtRaw": flash_premium_raw,
            "flashPremiumUsdt": _human(flash_premium_raw, USDT_DECIMALS),
            "netBeforeGasUsdtRaw": net_before_gas_raw,
            "netBeforeGasUsdt": _human(net_before_gas_raw, USDT_DECIMALS),
            "gasLimit": GAS_LIMIT,
            "totalGasLimitWithProofIfEnabled": TOTAL_GAS_LIMIT,
            "gasPriceGwei": gas_gwei,
            "ethPriceUsdt": eth_price_usdt,
            "estimatedGasCostUsdt": gas_cost_usdt,
            "estimatedNetAfterGasUsdt": _human(net_before_gas_raw, USDT_DECIMALS)
            - gas_cost_usdt,
        },
        "hash": {
            "resultHash": result_hash,
            "types": hash_types,
            "values": hash_values,
        },
    }


def _default_output_path() -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return REPORT_DIR / f"proof_report_{stamp}.json"


def _write_report(report: Dict, out_path: Optional[Path] = None) -> Path:
    path = out_path or _default_output_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _proof_native_quote_tuple(report: Dict) -> tuple:
    native = report["nativeQuote"]
    return (
        native["tokenIn"],
        native["tokenOut"],
        int(native["amountInRaw"]),
        int(native["amountOutRaw"]),
        int(native["expiry"]),
        bytes.fromhex(native["quoteIdHash"].removeprefix("0x")),
        bytes.fromhex(native["calldataHash"].removeprefix("0x")),
    )


def _send_onchain_proof(w3: Web3, report: Dict) -> Dict:
    if not Web3.is_address(QUOTE_PROOF_CONTRACT):
        raise ValueError(
            "QUOTE_PROOF_CONTRACT_ADDRESS is not set to a valid deployed QuoteProof address"
        )

    account = Account.from_key(
        PRIVATE_KEY if PRIVATE_KEY.startswith("0x") else "0x" + PRIVATE_KEY
    )
    proof = w3.eth.contract(
        address=Web3.to_checksum_address(QUOTE_PROOF_CONTRACT),
        abi=QUOTE_PROOF_ABI,
    )

    direction = int(report["opportunity"]["directionCode"])
    native_quote = _proof_native_quote_tuple(report)
    pool_amounts = [int(x) for x in report["uniswapQuote"]["poolAmountsRaw"]]

    fn = proof.functions.proveQuote(direction, native_quote, pool_amounts)
    nonce = _rpc_call(
        "get proof tx nonce",
        lambda: w3.eth.get_transaction_count(account.address, "pending"),
    )
    block = _rpc_call("get latest block for proof tx", lambda: w3.eth.get_block("latest"))
    priority = Web3.to_wei(PRIORITY_FEE_GWEI, "gwei")
    max_fee = 2 * int(block["baseFeePerGas"]) + priority

    tx = fn.build_transaction(
        {
            "from": account.address,
            "nonce": nonce,
            "chainId": int(w3.eth.chain_id),
            "type": 2,
            "maxFeePerGas": max_fee,
            "maxPriorityFeePerGas": priority,
            "gas": 1_500_000,
        }
    )
    signed = account.sign_transaction(tx)
    tx_hash = _rpc_call(
        "send QuoteProof tx",
        lambda: w3.eth.send_raw_transaction(signed.rawTransaction),
    )
    receipt = _rpc_call(
        "wait for QuoteProof receipt",
        lambda: w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180),
    )
    events = proof.events.QuoteCompared().process_receipt(receipt)
    event_args = dict(events[0]["args"]) if events else {}
    
    return {
        "txHash": tx_hash.hex(),
        "blockNumber": int(receipt["blockNumber"]),
        "status": int(receipt["status"]),
        "event": {
            k: (v.hex() if isinstance(v, bytes) else v)
            for k, v in event_args.items()
        },
    }


async def _generate_one_report(
    w3: Web3,
    native: NativeRFQClient,
    uni: UniswapV3Monitor,
    direction: str,
    size_weth: float,
    taker: str,
    gas_gwei: float,
    eth_price_usdt: float,
    gas_cost_usdt: float,
    out_path: Optional[Path] = None,
    emit_onchain: bool = False,
) -> Path:
    calculator = MEVCalculator(native, uni)
    eval_result = await calculator.evaluate(direction, size_weth, taker, gas_gwei)
    if eval_result is None:
        raise RuntimeError("Native firm quote fetch/evaluation failed")

    profit_result, firm_quote = eval_result
    report = build_report(
        w3,
        direction,
        size_weth,
        profit_result,
        firm_quote,
        gas_gwei,
        eth_price_usdt,
        gas_cost_usdt,
    )
    if emit_onchain:
        onchain = _send_onchain_proof(w3, report)
        report["onchainProof"] = onchain
        logger.info(
            "Emitted on-chain QuoteProof tx=%s status=%s",
            onchain["txHash"],
            onchain["status"],
        )

    written = _write_report(report, out_path)
    logger.info("Wrote proof report: %s", written)
    logger.info("resultHash=%s", report["hash"]["resultHash"])
    logger.info(
        "gross=$%.6f netBeforeGas=$%.6f estNetAfterGas=$%.6f",
        report["comparison"]["grossProfitUsdt"],
        report["comparison"]["netBeforeGasUsdt"],
        report["comparison"]["estimatedNetAfterGasUsdt"],
    )
    return written


async def _async_main() -> None:
    _setup_logging()
    args = _parse_args()

    if bool(args.direction) != bool(args.size_weth):
        raise SystemExit("--direction and --size-weth must be provided together")
    if args.out and not args.direction:
        raise SystemExit("--out is only supported with --direction and --size-weth")

    taker = _default_taker(args.taker)
    w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
    native = NativeRFQClient()
    uni = UniswapV3Monitor(ETH_RPC_HTTP, ETH_RPC_WS)

    try:
        logger.info("Initializing Uniswap V3 pool states...")
        await uni.initialize()

        if args.direction and args.size_weth:
            logger.info("Fetching Native orderbook...")
            await native.update_orderbook()
            gas_gwei, eth_price_usdt, gas_cost_usdt = _gas_and_eth_price(w3, uni)
            direction = args.direction
            size_weth = args.size_weth
            logger.info("Using forced opportunity: %s %.6f WETH", direction, size_weth)
            await _generate_one_report(
                w3,
                native,
                uni,
                direction,
                size_weth,
                taker,
                gas_gwei,
                eth_price_usdt,
                gas_cost_usdt,
                Path(args.out) if args.out else None,
                args.emit_onchain,
            )
        else:
            detector = OpportunityDetector(native, uni)
            uni_swaps_task = asyncio.create_task(uni.subscribe_swaps())
            tick = 0
            logger.info(
                "Watching for opportunities every %.2fs. Press Ctrl+C to stop.",
                ORDERBOOK_POLL_INTERVAL,
            )
            try:
                while True:
                    tick += 1
                    try:
                        await native.update_orderbook()
                        gas_gwei, eth_price_usdt, gas_cost_usdt = _gas_and_eth_price(w3, uni)
                        diag = detector.diagnose(gas_cost_usdt)
                        opp = diag.get("opportunity")
                        if opp is None:
                            logger.info(
                                "[watch #%d] no opportunity reason=%s "
                                "uni=%.2f native_bid=%.2f native_ask=%.2f "
                                "spreadA=%+.2fbps spreadB=%+.2fbps gas=$%.2f "
                                "best_size=%s best_profit=%s",
                                tick,
                                diag.get("reason"),
                                diag.get("uni_spot", 0),
                                diag.get("native_bid", 0),
                                diag.get("native_ask", 0),
                                diag.get("spread_a_bps", 0),
                                diag.get("spread_b_bps", 0),
                                diag.get("gas_cost_usdt", 0),
                                (
                                    f"{diag['best_size_weth']:.4f}"
                                    if "best_size_weth" in diag
                                    else "-"
                                ),
                                (
                                    f"${diag['best_profit_usdt']:.2f}"
                                    if "best_profit_usdt" in diag
                                    else "-"
                                ),
                            )
                        else:
                            logger.info(
                                "[watch #%d] detected %s %.6f WETH est_profit=$%.2f",
                                tick,
                                opp.direction,
                                opp.size_weth,
                                opp.estimated_profit_usdt,
                            )
                            await _generate_one_report(
                                w3,
                                native,
                                uni,
                                opp.direction,
                                opp.size_weth,
                                taker,
                                gas_gwei,
                                eth_price_usdt,
                                gas_cost_usdt,
                                emit_onchain=args.emit_onchain,
                            )
                    except KeyboardInterrupt:
                        raise
                    except Exception as exc:
                        logger.warning("[watch #%d] skipped after error: %s", tick, exc)
                    await asyncio.sleep(ORDERBOOK_POLL_INTERVAL)
            finally:
                uni_swaps_task.cancel()
                try:
                    await uni_swaps_task
                except asyncio.CancelledError:
                    pass
    except KeyboardInterrupt:
        logger.info("Stopped by user.")
    finally:
        await native.close()


def main() -> None:
    asyncio.run(_async_main())


if __name__ == "__main__":
    main()
