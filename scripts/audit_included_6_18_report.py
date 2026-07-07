#!/usr/bin/env python3
"""Build a realized-profit report for the 2026-06-18 included tx list.

The script is intentionally read-only with respect to chain state and live
processes. It reads:

- tx receipts / blocks through ETH_RPC_HTTP
- local Foundry ABI artifacts
- local CSV/diagnostic rows when they contain exact route metadata

Profit convention:

- gross = contract success event profit, or swept basket value for multi-leg
- gas = receipt.gasUsed * receipt.effectiveGasPrice
- bribe = transaction value / builder payment value, in ETH
- net = gross - gas - bribe, converted to USD with the historical WETH/USDC
  0.05% pool price at the tx block. USDC and USDT are treated as USD.
"""

from __future__ import annotations

import csv
import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from web3 import Web3


getcontext().prec = 80

ROOT = Path(__file__).resolve().parents[1]

WETH = Web3.to_checksum_address("0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2")
USDC = Web3.to_checksum_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")
USDT = Web3.to_checksum_address("0xdAC17F958D2ee523a2206206994597C13D831ec7")
DAI = Web3.to_checksum_address("0x6B175474E89094C44Da98b954EedeAC495271d0F")
UNI_V3_USDC_WETH_005 = Web3.to_checksum_address("0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640")

TOKEN_META = {
    WETH.lower(): ("WETH", 18),
    USDC.lower(): ("USDC", 6),
    USDT.lower(): ("USDT", 6),
    DAI.lower(): ("DAI", 18),
}

POOL_ABI = json.loads(
    """
[
  {"inputs":[],"name":"slot0","outputs":[
    {"internalType":"uint160","name":"sqrtPriceX96","type":"uint160"},
    {"internalType":"int24","name":"tick","type":"int24"},
    {"internalType":"uint16","name":"observationIndex","type":"uint16"},
    {"internalType":"uint16","name":"observationCardinality","type":"uint16"},
    {"internalType":"uint16","name":"observationCardinalityNext","type":"uint16"},
    {"internalType":"uint8","name":"feeProtocol","type":"uint8"},
    {"internalType":"bool","name":"unlocked","type":"bool"}
  ],"stateMutability":"view","type":"function"}
]
"""
)


@dataclass(frozen=True)
class StrategySpec:
    name: str
    contract: str
    artifact: str
    txs: list[str]


STRATEGIES = [
    StrategySpec(
        name="单池 callback",
        contract="0x6f256cAE568C73A0f3E643cdEF817E4312f5A183",
        artifact="contracts/out/NativeUniCallbackArb.sol/NativeUniCallbackArb.json",
        txs=[
            "0x3da72d62cb25b6d2e3d90c1b27b78187622769ed6cf9921243ab99e1168f59dd",
            "0x6039d8efe37d3c3bc5c13d38dcd3598400aad0c884cd0caff30bddf26db2d64e",
        ],
    ),
    StrategySpec(
        name="多池 router with Curve",
        contract="0x799Acc7253537D59B873Bcf3e284236764cD8B1f",
        artifact="contracts/out/NativeCurveRouterCallbackArb.sol/NativeCurveRouterCallbackArb.json",
        txs=[
            "0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207",
        ],
    ),
    StrategySpec(
        name="多池 router callback",
        contract="0x5017377b172462c53f135e8A59DF45b19Fc94618",
        artifact="contracts/out/NativeRouterCallbackArb.sol/NativeRouterCallbackArb.json",
        txs=[
            "0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b",
            "0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1",
            "0xb6cbf748e424eeba1087cc73a0e049b0c7caba6fc07912bd1bde8a4b204125e5",
            "0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569",
            "0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1",
            "0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44",
            "0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4",
            "0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e",
            "0xabd30e4bd4839949da406df97d2d5acbe611c5cb59b76238d62b70d6a430e890",
            "0x735f8e96434dbbf8a481e74635c39456a064d5b768fc8bff6103622c9fd9547d",
            "0x1bde4d51ae628796cef017d4b7d485992acff854b97a97b513f599f956ee82bb",
            "0xf91d3a65c2ecdb2e94688bc850d230d76367d4bd975f8ab780faf94c2406d407",
            "0xc6b710afcd4b0198e6fea57865cfb85b4bbc3cfc85d697c663d72c748f8bfbdf",
            "0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705",
            "0xf0ef97e140a555665675b9cdea1daf85bdbce5747a2f95bd641e6c38551d24b5",
            "0xa57a045fbaa11db7036d9c5170b7d2a54fa880e0bca263ba90d3729cb8e26bde",
            "0x1f7ce5cec83c42a5a14078a3dcc5fc117dac896f9a0a792853969253f851d285",
            "0xea57f0fa2ed7b29c5bab0a22eedd02aa8a0f4f13954ae0a30f72f1f2b90e3a13",
            "0xde1fa3a24dba935c33d845415b24767b0392d4cc8695632b1c47c4dfe34e0c89",
            "0x71debdd7c0dcc6d27599fbca898c98182017cbd1a99015f67941e831a5dec616",
            "0x2d5be4179825ba09e51598c5cb9564db3c5c79067c5a3ee95ab52d64248a8d1e",
        ],
    ),
    StrategySpec(
        name="Morpho + Native + UniV3",
        contract="0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d",
        artifact="contracts/out/MorphoNativeUniV3WethUsdcArb.sol/MorphoNativeUniV3WethUsdcArb.json",
        txs=[
            "0x1b444dbde4b15d535f068f03de7cb75790edd49d9b2bfe194c5dab03a96de1cf",
            "0x8a50d2ebd692f7542b81663b0fe3657345880b7c5097308ba7696618f02f88e7",
            "0x68a15e03b2acf8179857049945d79f1b5f290fd3fb4e5102072964a58295f030",
            "0x7295d643e0e8de59aa4923914a3728d9421b5c1118c6f9d200e66031b480cc13",
            "0x68a03173a9935b18b57273057d19e8c96b4aa394ff537ad0202c4c45a83399da",
            "0xc73db49c924065bcb9021fcf56adf1c61135e15a58e7e30481562500951c6be8",
            "0x6c22811ff6631c83c3aec405a31224131f0f7eacbbc298d0e430594c3d47fb3c",
            "0x82b107cd4650557eae7387f1b6489b6544e3972a3b4b348d1bea927c2b2a14bf",
            "0x942d1ea133af5a53f62734a6b2c76df68679a7658579629868e9de5000095055",
        ],
    ),
    StrategySpec(
        name="Multi-leg Morpho Native",
        contract="0x52497244d29803F72853FF5Bc5d9017514aA3f7E",
        artifact="contracts/out/MultiLegMorphoNativeArb.sol/MultiLegMorphoNativeArb.json",
        txs=[
            "0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6",
            "0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455",
            "0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123",
        ],
    ),
]

NATIVE_WETH_SIZE_OVERRIDES = {
    # Included multi-leg txs validated in
    # diagnostics/multileg_included_0x0554_0x13bd_leg_quote_vs_actual.json.
    "0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455": [
        Decimal("56.61625530653649")
    ],
    "0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123": [
        Decimal("43.31965408623921")
    ],
}


@dataclass
class Row:
    strategy: str
    contract: str
    tx: str
    block: int
    timestamp: int
    profit_symbol: str
    gross_usd: Decimal
    gas_usd: Decimal
    bribe_usd: Decimal
    net_usd: Decimal
    eth_usd: Decimal
    gas_eth: Decimal
    bribe_eth: Decimal
    native_side: str
    native_sizes_weth: list[Decimal] = field(default_factory=list)
    total_weth_size: Decimal = Decimal(0)
    event_name: str = ""
    note: str = ""


def load_env() -> None:
    env_path = ROOT / ".env"
    for line in env_path.read_text(errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def dec_token(raw: int, token: str) -> Decimal:
    _, decimals = TOKEN_META[token.lower()]
    return Decimal(raw) / (Decimal(10) ** decimals)


def token_symbol(token: str) -> str:
    return TOKEN_META[token.lower()][0]


def stable_value(token: str, amount: Decimal, eth_usd: Decimal) -> Decimal:
    symbol = token_symbol(token)
    if symbol in {"USDC", "USDT", "DAI"}:
        return amount
    if symbol == "WETH":
        return amount * eth_usd
    raise ValueError(f"unsupported token for valuation: {token}")


def artifact_abi(rel: str) -> list[dict[str, Any]]:
    return json.loads((ROOT / rel).read_text())["abi"]


def contract_for(w3: Web3, spec: StrategySpec):
    return w3.eth.contract(
        address=Web3.to_checksum_address(spec.contract),
        abi=artifact_abi(spec.artifact),
    )


def process_logs(contract, receipt) -> list[Any]:
    decoded = []
    for log in receipt.logs:
        if log["address"].lower() != contract.address.lower():
            continue
        for event_abi in contract.abi:
            if event_abi.get("type") != "event":
                continue
            evt = getattr(contract.events, event_abi["name"])()
            try:
                decoded.append(evt.process_log(log))
                break
            except Exception:
                pass
    return decoded


def eth_usd_at_block(w3: Web3, block: int, cache: dict[int, Decimal]) -> Decimal:
    if block in cache:
        return cache[block]
    pool = w3.eth.contract(address=UNI_V3_USDC_WETH_005, abi=POOL_ABI)
    sqrt_price = Decimal(pool.functions.slot0().call(block_identifier=block)[0])
    raw = (sqrt_price * sqrt_price) / (Decimal(2) ** 192)
    weth_per_usdc = raw * (Decimal(10) ** (6 - 18))
    price = Decimal(1) / weth_per_usdc
    cache[block] = price
    return price


def find_csv_rows() -> dict[str, list[dict[str, str]]]:
    hits: dict[str, list[dict[str, str]]] = defaultdict(list)
    for p in (ROOT / "reports").glob("*.csv"):
        try:
            rows = csv.DictReader(p.open(errors="ignore"))
            for row in rows:
                hay = " ".join(str(v) for v in row.values())
                if "0x" not in hay:
                    continue
                for key in ("tx_hash", "tx"):
                    tx = row.get(key, "")
                    if tx and tx.startswith("0x"):
                        r = dict(row)
                        r["_csv"] = p.name
                        hits[tx.lower()].append(r)
        except Exception:
            continue
    return hits


def first_csv(hit_rows: list[dict[str, str]], predicate) -> dict[str, str] | None:
    for row in hit_rows:
        try:
            if predicate(row):
                return row
        except Exception:
            continue
    return None


def native_sizes_from_multileg_trace(tx_hash: str) -> list[Decimal]:
    override = NATIVE_WETH_SIZE_OVERRIDES.get(tx_hash.lower())
    if override:
        return override
    short = tx_hash[2:10].lower()
    for p in (ROOT / "diagnostics" / "multileg_missed_traces").glob(f"*{short}*.json"):
        if "trace_result" not in p.name and "included_trace_result" not in p.name:
            continue
        data = json.loads(p.read_text())
        sizes: list[Decimal] = []
        for block_data in data.get("blocks", {}).values():
            for step in block_data.get("step_summaries", []):
                if str(step.get("venue", "")).lower() == "native" and step.get("actual_out"):
                    pair = str(step.get("pair", ""))
                    if pair.upper() == "USDC->WETH":
                        sizes.append(Decimal(str(step["actual_out"])))
            if sizes:
                return sizes
    return []


def decode_trade(
    spec: StrategySpec,
    contract,
    tx_obj,
    events: list[Any],
    csv_rows: list[dict[str, str]],
) -> tuple[str, list[Decimal], Decimal, str]:
    fn, params = contract.decode_function_input(tx_obj.input)
    name = spec.name
    note = ""

    if name == "多池 router callback":
        p = params["p"]
        sizes = [Decimal(int(leg["amountSpecified"])) / Decimal(10**18) for leg in p["legs"]]
        return "Native buy WETH", sizes, sum(sizes, Decimal(0)), note

    if name == "多池 router with Curve":
        p = params["p"]
        sizes = [Decimal(int(leg["amountSpecified"])) / Decimal(10**18) for leg in p["legs"]]
        return "Native buy WETH", sizes, sum(sizes, Decimal(0)), note

    if name == "单池 callback":
        p = params["p"]
        native_in = Web3.to_checksum_address(p["nativeTokenIn"])
        amount = abs(Decimal(int(p["amountSpecified"]))) / Decimal(10**18)
        row = first_csv(csv_rows, lambda r: r.get("size"))
        if row:
            try:
                amount = Decimal(row["size"])
            except Exception:
                pass
        if native_in.lower() == WETH.lower():
            return "Native sell WETH", [amount], amount, note
        return "Native buy WETH", [amount], amount, note

    if name == "Morpho + Native + UniV3":
        p = params["p"]
        direction = int(p["direction"])
        if direction == 0:
            size = Decimal(int(p["flashAmount"])) / Decimal(10**18)
            return "Native sell WETH", [size], size, note
        size = Decimal(int(p["minNativeAmountOut"])) / Decimal(10**18)
        row = first_csv(csv_rows, lambda r: r.get("native_out"))
        if row:
            try:
                size = Decimal(row["native_out"])
            except Exception:
                pass
        return "Native buy WETH", [size], size, note

    if name == "Multi-leg Morpho Native":
        sizes = native_sizes_from_multileg_trace(tx_obj.hash.hex())
        if not sizes:
            note = "Native WETH size from trace unavailable; using empty size."
        return "Native buy WETH", sizes, sum(sizes, Decimal(0)), note

    raise ValueError(f"unknown strategy {name}")


def gross_from_events(
    spec: StrategySpec,
    events: list[Any],
    eth_usd: Decimal,
) -> tuple[str, Decimal, str, Decimal]:
    """Return profit_symbol, gross_usd, event_name, bribe_from_event_eth."""
    if spec.name == "单池 callback":
        for ev in events:
            if ev.event == "CallbackArbExecuted":
                token = Web3.to_checksum_address(ev.args["profitToken"])
                amt = dec_token(int(ev.args["profit"]), token)
                return token_symbol(token), stable_value(token, amt, eth_usd), ev.event, Decimal(0)

    if spec.name == "多池 router callback":
        for ev in events:
            if ev.event == "RouterCallbackArbExecuted":
                token = Web3.to_checksum_address(ev.args["quoteToken"])
                amt = dec_token(int(ev.args["profit"]), token)
                return token_symbol(token), stable_value(token, amt, eth_usd), ev.event, Decimal(0)

    if spec.name == "多池 router with Curve":
        for ev in events:
            if ev.event == "CurveRouterCallbackArbExecuted":
                token = Web3.to_checksum_address(ev.args["finalQuoteToken"])
                amt = dec_token(int(ev.args["profit"]), token)
                return token_symbol(token), stable_value(token, amt, eth_usd), ev.event, Decimal(0)

    if spec.name == "Morpho + Native + UniV3":
        for ev in events:
            if ev.event == "MorphoNativeUniV3ArbExecuted":
                direction = int(ev.args["direction"])
                token = WETH if direction == 0 else USDC
                amt = dec_token(int(ev.args["profit"]), token)
                bribe_eth = Decimal(int(ev.args["coinbaseBribeWei"])) / Decimal(10**18)
                return token_symbol(token), stable_value(token, amt, eth_usd), ev.event, bribe_eth

    if spec.name == "Multi-leg Morpho Native":
        total = Decimal(0)
        symbols = []
        bribe_eth = Decimal(0)
        for ev in events:
            if ev.event == "Swept":
                token = Web3.to_checksum_address(ev.args["token"])
                if token.lower() in TOKEN_META:
                    amt = dec_token(int(ev.args["amount"]), token)
                    total += stable_value(token, amt, eth_usd)
                    symbols.append(token_symbol(token))
            elif ev.event == "BuilderPayment":
                bribe_eth = Decimal(int(ev.args["amount"])) / Decimal(10**18)
        if total:
            return "+".join(sorted(set(symbols))) or "basket", total, "Swept/BuilderPayment", bribe_eth

    raise ValueError(f"missing profit event for {spec.name}")


def fmt_decimal(d: Decimal, places: int = 6) -> str:
    q = Decimal(10) ** -places
    return f"{d.quantize(q):f}"


def main() -> int:
    load_env()
    rpc = os.environ.get("ETH_RPC_HTTP")
    if not rpc:
        raise SystemExit("ETH_RPC_HTTP missing")
    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 40}))
    if not w3.is_connected():
        raise SystemExit("RPC not connected")

    csv_hits = find_csv_rows()
    price_cache: dict[int, Decimal] = {}
    rows: list[Row] = []

    for spec in STRATEGIES:
        contract = contract_for(w3, spec)
        for tx_hash in spec.txs:
            tx_obj = w3.eth.get_transaction(tx_hash)
            receipt = w3.eth.get_transaction_receipt(tx_hash)
            block = int(receipt.blockNumber)
            block_data = w3.eth.get_block(block)
            eth_usd = eth_usd_at_block(w3, block, price_cache)
            events = process_logs(contract, receipt)
            profit_symbol, gross_usd, event_name, event_bribe_eth = gross_from_events(spec, events, eth_usd)
            bribe_eth = event_bribe_eth or (Decimal(int(tx_obj.value)) / Decimal(10**18))
            gas_eth = Decimal(int(receipt.gasUsed)) * Decimal(int(receipt.effectiveGasPrice)) / Decimal(10**18)
            gas_usd = gas_eth * eth_usd
            bribe_usd = bribe_eth * eth_usd
            net_usd = gross_usd - gas_usd - bribe_usd
            side, sizes, total_size, note = decode_trade(
                spec, contract, tx_obj, events, csv_hits.get(tx_hash.lower(), [])
            )
            rows.append(
                Row(
                    strategy=spec.name,
                    contract=Web3.to_checksum_address(spec.contract),
                    tx=tx_hash,
                    block=block,
                    timestamp=int(block_data.timestamp),
                    profit_symbol=profit_symbol,
                    gross_usd=gross_usd,
                    gas_usd=gas_usd,
                    bribe_usd=bribe_usd,
                    net_usd=net_usd,
                    eth_usd=eth_usd,
                    gas_eth=gas_eth,
                    bribe_eth=bribe_eth,
                    native_side=side,
                    native_sizes_weth=sizes,
                    total_weth_size=total_size,
                    event_name=event_name,
                    note=note,
                )
            )

    out_csv = ROOT / "reports" / "included_6_18_realized_profit_report.csv"
    out_json = ROOT / "reports" / "included_6_18_realized_profit_report.json"
    out_md = ROOT / "reports" / "included_6_18_realized_profit_report.md"

    fieldnames = [
        "strategy",
        "contract",
        "tx",
        "block",
        "timestamp",
        "profit_symbol",
        "gross_usd",
        "gas_usd",
        "bribe_usd",
        "net_usd",
        "eth_usd",
        "gas_eth",
        "bribe_eth",
        "native_side",
        "native_leg_count",
        "native_sizes_weth",
        "total_weth_size",
        "event_name",
        "note",
    ]
    with out_csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "strategy": r.strategy,
                    "contract": r.contract,
                    "tx": r.tx,
                    "block": r.block,
                    "timestamp": r.timestamp,
                    "profit_symbol": r.profit_symbol,
                    "gross_usd": str(r.gross_usd),
                    "gas_usd": str(r.gas_usd),
                    "bribe_usd": str(r.bribe_usd),
                    "net_usd": str(r.net_usd),
                    "eth_usd": str(r.eth_usd),
                    "gas_eth": str(r.gas_eth),
                    "bribe_eth": str(r.bribe_eth),
                    "native_side": r.native_side,
                    "native_leg_count": len(r.native_sizes_weth),
                    "native_sizes_weth": ";".join(str(x) for x in r.native_sizes_weth),
                    "total_weth_size": str(r.total_weth_size),
                    "event_name": r.event_name,
                    "note": r.note,
                }
            )

    detail_json = []
    for r in rows:
        item: dict[str, Any] = {}
        for k, v in r.__dict__.items():
            if isinstance(v, Decimal):
                item[k] = str(v)
            elif isinstance(v, list):
                item[k] = [str(x) if isinstance(x, Decimal) else x for x in v]
            else:
                item[k] = v
        detail_json.append(item)
    out_json.write_text(json.dumps(detail_json, indent=2, ensure_ascii=False))

    by_strategy: dict[str, dict[str, Any]] = {}
    total = {
        "count": 0,
        "gross": Decimal(0),
        "net": Decimal(0),
        "weth": Decimal(0),
        "buy_count": 0,
        "sell_count": 0,
        "buy_sizes": [],
        "sell_sizes": [],
    }
    for r in rows:
        s = by_strategy.setdefault(
            r.strategy,
            {
                "contract": r.contract,
                "count": 0,
                "gross": Decimal(0),
                "net": Decimal(0),
                "weth": Decimal(0),
                "buy_count": 0,
                "sell_count": 0,
                "buy_sizes": [],
                "sell_sizes": [],
            },
        )
        for acc in (s, total):
            acc["count"] += 1
            acc["gross"] += r.gross_usd
            acc["net"] += r.net_usd
            acc["weth"] += r.total_weth_size
            if "buy" in r.native_side.lower():
                acc["buy_count"] += len(r.native_sizes_weth)
                acc["buy_sizes"].extend(r.native_sizes_weth)
            elif "sell" in r.native_side.lower():
                acc["sell_count"] += len(r.native_sizes_weth)
                acc["sell_sizes"].extend(r.native_sizes_weth)

    md_lines = [
        "# 6/18 Included Arbitrage Realized Profit Report",
        "",
        "口径：gross 取链上成功事件/扫出 basket；net = gross - receipt 真实 gas fee - tx.value/BuilderPayment 直接 bribe。ETH 成本按交易区块 Uni V3 WETH/USDC 0.05% 历史价格折算；USDC/USDT/DAI 视作 USD。",
        "",
        "## Overall",
        "",
        "| Scope | Arbitrages | Gross USD | Net USD | Total WETH Size | Native Buy WETH Count | Native Sell WETH Count |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| 合计 | {total['count']} | {fmt_decimal(total['gross'], 2)} | {fmt_decimal(total['net'], 2)} | {fmt_decimal(total['weth'], 2)} | {total['buy_count']} | {total['sell_count']} |",
        "",
        f"- Native buy WETH sizes: {', '.join(fmt_decimal(x, 2) for x in total['buy_sizes'])}",
        f"- Native sell WETH sizes: {', '.join(fmt_decimal(x, 2) for x in total['sell_sizes']) if total['sell_sizes'] else 'none'}",
        "",
        "## By Strategy",
        "",
        "| Strategy | Contract | Arbitrages | Gross USD | Net USD | Total WETH Size | Native Buy Count | Native Buy Sizes WETH | Native Sell Count | Native Sell Sizes WETH |",
        "|---|---|---:|---:|---:|---:|---:|---|---:|---|",
    ]
    for name, s in by_strategy.items():
        md_lines.append(
            "| "
            + " | ".join(
                [
                    name,
                    s["contract"],
                    str(s["count"]),
                    fmt_decimal(s["gross"], 2),
                    fmt_decimal(s["net"], 2),
                    fmt_decimal(s["weth"], 2),
                    str(s["buy_count"]),
                    ", ".join(fmt_decimal(x, 2) for x in s["buy_sizes"]) or "-",
                    str(s["sell_count"]),
                    ", ".join(fmt_decimal(x, 2) for x in s["sell_sizes"]) or "-",
                ]
            )
            + " |"
        )

    md_lines += [
        "",
        "## Per Transaction",
        "",
        "| Strategy | Tx | Block | Native Side | WETH Size | Gross USD | Gas USD | Bribe USD | Net USD | Event |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in rows:
        md_lines.append(
            "| "
            + " | ".join(
                [
                    r.strategy,
                    f"[{r.tx[:10]}](https://etherscan.io/tx/{r.tx})",
                    str(r.block),
                    r.native_side,
                    fmt_decimal(r.total_weth_size, 2),
                    fmt_decimal(r.gross_usd, 2),
                    fmt_decimal(r.gas_usd, 2),
                    fmt_decimal(r.bribe_usd, 2),
                    fmt_decimal(r.net_usd, 2),
                    r.event_name,
                ]
            )
            + " |"
        )

    out_md.write_text("\n".join(md_lines) + "\n")
    print(out_md)
    print(out_csv)
    print(out_json)
    print(f"TOTAL count={total['count']} gross={fmt_decimal(total['gross'])} net={fmt_decimal(total['net'])} weth={fmt_decimal(total['weth'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
