"""
uniswap_v3_pool.py - Real-time Uniswap V3 WETH/USDT pool monitor.

Maintains live pool state (sqrtPriceX96, tick, liquidity) for 3 fee-tier pools.
Subscribes to Swap events via WebSocket for instant updates.
Computes VWAP for arbitrary trade sizes using the 切割法 (discrete chunking method).

Tick math is a bit-perfect Python port of Uniswap's TickMath.sol.
切割法 routing is adapted from the smart_router reference implementation.
"""

import asyncio
import json
import logging
import time
import random
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests
import websockets
from web3 import Web3

from config.settings import (
    WETH_ADDRESS, USDT_ADDRESS, USDT_DECIMALS, UNISWAP_POOLS,
    CHUNK_SIZE_WETH, TICK_REFRESH_INTERVAL, TICK_SCAN_RANGE,
    RPC_BATCH_SIZE, RPC_MAX_RETRIES, RPC_BACKOFF_BASE, RPC_TIMEOUT, RPC_BATCH_DELAY,
)

logger = logging.getLogger(__name__)

# ─── Constants ────────────────────────────────────────────────────────────────
Q96       = 2 ** 96
MASK_128  = (1 << 128) - 1
MIN_TICK  = -887272
MAX_TICK  =  887272

# keccak256("Swap(address,address,int256,int256,uint160,uint128,int24)")
SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

# ─── ABIs ─────────────────────────────────────────────────────────────────────
_POOL_ABI = [
    {"inputs": [], "name": "slot0", "outputs": [
        {"name": "sqrtPriceX96",              "type": "uint160"},
        {"name": "tick",                      "type": "int24"},
        {"name": "observationIndex",          "type": "uint16"},
        {"name": "observationCardinality",    "type": "uint16"},
        {"name": "observationCardinalityNext","type": "uint16"},
        {"name": "feeProtocol",               "type": "uint8"},
        {"name": "unlocked",                  "type": "bool"},
    ], "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "liquidity", "outputs": [
        {"name": "", "type": "uint128"}
    ], "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "token0", "outputs": [
        {"name": "", "type": "address"}
    ], "stateMutability": "view", "type": "function"},
    {"inputs": [{"name": "wordPosition", "type": "int16"}], "name": "tickBitmap", "outputs": [
        {"name": "", "type": "uint256"}
    ], "stateMutability": "view", "type": "function"},
    {"inputs": [{"name": "tick", "type": "int24"}], "name": "ticks", "outputs": [
        {"name": "liquidityGross", "type": "uint128"},
        {"name": "liquidityNet",   "type": "int128"},
        {"name": "feeGrowthOutside0X128",           "type": "uint256"},
        {"name": "feeGrowthOutside1X128",           "type": "uint256"},
        {"name": "tickCumulativeOutside",           "type": "int56"},
        {"name": "secondsPerLiquidityOutsideX128",  "type": "uint160"},
        {"name": "secondsOutside",                  "type": "uint32"},
        {"name": "initialized",                     "type": "bool"},
    ], "stateMutability": "view", "type": "function"},
]


# ─── Tick math (bit-perfect port of Uniswap TickMath.sol) ────────────────────

def tick_to_sqrt_price_x96(tick: int) -> int:
    abs_tick = abs(tick)
    assert abs_tick <= MAX_TICK
    r = 0xfffcb933bd6fad37aa2d162d1a594001 if (abs_tick & 0x1) else (1 << 128)
    _MAGIC = [
        (0x2,     0xfff97272373d413259a46990580e213a),
        (0x4,     0xfff2e50f5f656932ef12357cf3c7fdcc),
        (0x8,     0xffe5caca7e10e4e61c3624eaa0941cd0),
        (0x10,    0xffcb9843d60f6159c9db58835c926644),
        (0x20,    0xff973b41fa98c081472e6896dfb254c0),
        (0x40,    0xff2ea16466c96a3843ec78b326b52861),
        (0x80,    0xfe5dee046a99a2a811c461f1969c3053),
        (0x100,   0xfcbe86c7900a88aedcffc83b479aa3a4),
        (0x200,   0xf987a7253ac413176f2b074cf7815e54),
        (0x400,   0xf3392b0822b70005940c7a398e4b70f3),
        (0x800,   0xe7159475a2c29b7443b29c7fa6e889d9),
        (0x1000,  0xd097f3bdfd2022b8845ad8f792aa5825),
        (0x2000,  0xa9f746462d870fdf8a65dc1f90e061e5),
        (0x4000,  0x70d869a156d2a1b890bb3df62baf32f7),
        (0x8000,  0x31be135f97d08fd981231505542fcfa6),
        (0x10000, 0x9aa508b5b7a84e1c677de54f3e99bc9),
        (0x20000, 0x5d6af8dedb81196699c329225ee604),
        (0x40000, 0x2216e584f5fa1ea926041bedfe98),
        (0x80000, 0x48a170391f7dc42444e8fa2),
    ]
    for shift, magic in _MAGIC:
        if abs_tick & shift:
            r = (r * magic) >> 128
    if tick > 0:
        r = (2 ** 256 - 1) // r
    return (r >> 32) + (0 if (r % (1 << 32) == 0) else 1)


def get_amount0_delta(sqrt_a: int, sqrt_b: int, L: int) -> int:
    if sqrt_a > sqrt_b:
        sqrt_a, sqrt_b = sqrt_b, sqrt_a
    return ((L << 96) * (sqrt_b - sqrt_a) + sqrt_a * sqrt_b - 1) // (sqrt_a * sqrt_b)


def get_amount1_delta(sqrt_a: int, sqrt_b: int, L: int) -> int:
    if sqrt_a > sqrt_b:
        sqrt_a, sqrt_b = sqrt_b, sqrt_a
    return (L * (sqrt_b - sqrt_a)) // Q96


def sqrt_price_to_quote_per_weth(
    sqrt_price_x96: int,
    token0_is_weth: bool,
    quote_decimals: int = USDT_DECIMALS,
) -> float:
    """Convert sqrtPriceX96 to human-readable quote-token/WETH price."""
    p_raw = (sqrt_price_x96 / Q96) ** 2
    # p_raw = token1/token0 ratio in raw units
    adjustment = 10 ** (18 - quote_decimals)
    if token0_is_weth:
        return p_raw * adjustment
    else:
        return (1.0 / p_raw) * adjustment if p_raw > 0 else 0.0


def sqrt_price_to_usdt_per_weth(sqrt_price_x96: int, token0_is_weth: bool) -> float:
    return sqrt_price_to_quote_per_weth(sqrt_price_x96, token0_is_weth, USDT_DECIMALS)


# ─── RPC helpers ──────────────────────────────────────────────────────────────

_http_session = requests.Session()


def _rpc_call(rpc_url: str, payload):
    for attempt in range(RPC_MAX_RETRIES + 1):
        try:
            resp = _http_session.post(rpc_url, json=payload, timeout=RPC_TIMEOUT)
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(RPC_BACKOFF_BASE * (2 ** attempt), 20) + random.random() * 0.2)
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            if attempt == RPC_MAX_RETRIES:
                raise
            time.sleep(min(RPC_BACKOFF_BASE * (2 ** attempt), 20) + random.random() * 0.2)
    raise RuntimeError("RPC failed after retries")


def _eth_call(rpc_url: str, to: str, data: str, block_hex: str = "latest") -> str:
    r = _rpc_call(rpc_url, {
        "jsonrpc": "2.0", "id": 1, "method": "eth_call",
        "params": [{"to": to, "data": data}, block_hex],
    })
    return r.get("result", "0x")


# ─── Tick structure fetching ──────────────────────────────────────────────────

def _fetch_initialized_ticks(
    rpc_url: str, w3: Web3, pool_addr: str,
    tick_spacing: int, current_tick: int,
    range_ticks: int = TICK_SCAN_RANGE,
) -> List[int]:
    pool = w3.eth.contract(address=pool_addr, abi=_POOL_ABI)
    c_lo = (current_tick - range_ticks) // tick_spacing
    c_hi = (current_tick + range_ticks) // tick_spacing
    words = list(range(c_lo // 256 - 1, c_hi // 256 + 2))

    bitmaps: Dict[int, int] = {}
    for i in range(0, len(words), RPC_BATCH_SIZE):
        batch = words[i : i + RPC_BATCH_SIZE]
        payload = [
            {"jsonrpc": "2.0", "id": j, "method": "eth_call",
             "params": [{"to": pool_addr,
                         "data": pool.functions.tickBitmap(wp)._encode_transaction_data()},
                        "latest"]}
            for j, wp in enumerate(batch)
        ]
        data = _rpc_call(rpc_url, payload)
        if isinstance(data, dict):
            data = [data]
        data.sort(key=lambda x: x.get("id", 0))
        for idx, r in enumerate(data):
            result = r.get("result", "")
            if result and result not in ("0x", None):
                bitmaps[batch[idx]] = int(result, 16)
        if RPC_BATCH_DELAY > 0:
            time.sleep(RPC_BATCH_DELAY)

    ticks = []
    for wp, bm in bitmaps.items():
        if bm == 0:
            continue
        for bit in range(256):
            if bm & (1 << bit):
                ticks.append((wp * 256 + bit) * tick_spacing)
    ticks.sort()
    return ticks


def _fetch_tick_liquidity_net(
    rpc_url: str, w3: Web3, pool_addr: str, ticks: List[int]
) -> Dict[int, int]:
    pool = w3.eth.contract(address=pool_addr, abi=_POOL_ABI)
    result: Dict[int, int] = {}

    for i in range(0, len(ticks), RPC_BATCH_SIZE):
        batch = ticks[i : i + RPC_BATCH_SIZE]
        payload = [
            {"jsonrpc": "2.0", "id": j, "method": "eth_call",
             "params": [{"to": pool_addr,
                         "data": pool.functions.ticks(t)._encode_transaction_data()},
                        "latest"]}
            for j, t in enumerate(batch)
        ]
        data = _rpc_call(rpc_url, payload)
        if isinstance(data, dict):
            data = [data]
        data.sort(key=lambda x: x.get("id", 0))
        for idx, r in enumerate(data):
            raw = r.get("result", "")
            if raw and raw not in ("0x", None):
                # ABI decode: liquidityGross (uint128) + liquidityNet (int128) are first two words
                raw_hex = raw[2:]
                liq_net_raw = int(raw_hex[64:128], 16) & MASK_128
                liq_net = liq_net_raw - (1 << 128) if liq_net_raw >= (1 << 127) else liq_net_raw
                result[batch[idx]] = liq_net
        if RPC_BATCH_DELAY > 0:
            time.sleep(RPC_BATCH_DELAY)

    return result


# ─── Pool state dataclass ─────────────────────────────────────────────────────

@dataclass
class PoolState:
    address: str
    fee: int
    tick_spacing: int
    name: str
    token0: str
    token0_is_weth: bool
    # Updated on every Swap event
    sqrt_price_x96: int = 0
    current_tick: int   = 0
    liquidity: int      = 0
    # Updated periodically (mint/burn events change these)
    initialized_ticks: List[int]      = field(default_factory=list)
    tick_data: Dict[int, int]         = field(default_factory=dict)
    last_tick_refresh: float          = 0.0
    # Spot price cache
    spot_price: float = 0.0


# ─── 切割法 routing helpers ────────────────────────────────────────────────────

def _gross_up(amount_net: int, fee: int) -> int:
    return (amount_net * 1_000_000 + (1_000_000 - fee) - 1) // (1_000_000 - fee)


def _net_down(amount_gross: int, fee: int) -> int:
    return (amount_gross * (1_000_000 - fee)) // 1_000_000


def _partial_fill_ask(L: int, sqrt_p_start: int, target0: int):
    """USDT needed to buy target0 WETH (token0 out) within one tick. Returns (usdt, sqrtP_new)."""
    num = L * Q96 * sqrt_p_start
    den = L * Q96 - target0 * sqrt_p_start
    if den <= 0:
        return None, None
    sqrt_p_new = num // den
    dy = L * (sqrt_p_new - sqrt_p_start) // Q96
    return dy, sqrt_p_new


def _partial_fill_bid(L: int, sqrt_p_start: int, target0: int):
    """USDT received for selling target0 WETH (token0 in) within one tick. Returns (usdt, sqrtP_new)."""
    num = L * Q96 * sqrt_p_start
    den = L * Q96 + target0 * sqrt_p_start
    sqrt_p_new = num // den
    dy = L * (sqrt_p_start - sqrt_p_new) // Q96
    return dy, sqrt_p_new


def _make_routing_state(ps: PoolState, side: str) -> dict:
    """Build mutable routing state for one pool from current PoolState snapshot."""
    if ps.token0_is_weth:
        zero_for_one = (side == "bid")   # bid=sell WETH(token0)→USDT; ask=buy WETH need USDT→WETH
    else:
        zero_for_one = (side == "ask")   # ask=buy WETH(token1); bid=sell WETH(token1)

    ticks = ps.initialized_ticks
    ct = ps.current_tick
    if zero_for_one:
        idx = bisect_right(ticks, ct) - 1
    else:
        idx = bisect_right(ticks, ct)

    return {
        "address":       ps.address,
        "name":          ps.name,
        "fee":           ps.fee,
        "token0_is_weth": ps.token0_is_weth,
        "zero_for_one":  zero_for_one,
        "sqrtP":         ps.sqrt_price_x96,
        "L":             ps.liquidity,
        "current_tick":  ct,
        "ticks":         ticks,
        "tick_idx":      idx,
        "tick_data":     ps.tick_data,
    }


def _next_sqrt_boundary(rs: dict) -> Tuple[int, int]:
    """Return (tick, sqrtP) for next tick boundary in trade direction."""
    ticks, idx = rs["ticks"], rs["tick_idx"]
    if rs["zero_for_one"]:
        t = ticks[idx] if idx >= 0 else MIN_TICK
    else:
        t = ticks[idx] if idx < len(ticks) else MAX_TICK
    return t, tick_to_sqrt_price_x96(t)


def _preview_chunk(rs: dict, desired_weth_gross: int, side: str) -> Optional[dict]:
    """
    Preview filling up to desired_weth_gross raw WETH within next tick boundary.
    Returns fill dict or None if pool cannot fill.
    """
    if desired_weth_gross <= 0 or rs["L"] <= 0:
        return None

    sqrtP, L, fee = rs["sqrtP"], rs["L"], rs["fee"]
    tick_next, sqrtP_next = _next_sqrt_boundary(rs)

    if rs["zero_for_one"] and sqrtP_next >= sqrtP:
        return None
    if not rs["zero_for_one"] and sqrtP_next <= sqrtP:
        return None

    token0_is_weth = rs["token0_is_weth"]

    if side == "ask":
        # Buying WETH: WETH is token0 output (if token0_is_weth) or token1 output
        if token0_is_weth:
            # one_for_zero (USDT→WETH): token0 out
            capacity = get_amount0_delta(sqrtP, sqrtP_next, L)
            if desired_weth_gross <= capacity:
                usdt_net, sqrtP_new = _partial_fill_ask(L, sqrtP, desired_weth_gross)
                if usdt_net is None:
                    return None
                weth_fill = desired_weth_gross
                crossed = False
            else:
                usdt_net = get_amount1_delta(sqrtP, sqrtP_next, L)
                sqrtP_new = sqrtP_next
                weth_fill = capacity
                crossed = True
            usdt_gross = _gross_up(usdt_net, fee)
        else:
            # zero_for_one (USDT→WETH token1 out): capacity in token1
            capacity = get_amount1_delta(sqrtP_next, sqrtP, L)
            if desired_weth_gross <= capacity:
                sqrtP_new = sqrtP - (desired_weth_gross * Q96) // L
                if sqrtP_new < sqrtP_next:
                    sqrtP_new = sqrtP_next
                usdt_net = get_amount0_delta(sqrtP_new, sqrtP, L)
                weth_fill = get_amount1_delta(sqrtP_new, sqrtP, L)
                crossed = False
            else:
                usdt_net = get_amount0_delta(sqrtP_next, sqrtP, L)
                sqrtP_new = sqrtP_next
                weth_fill = capacity
                crossed = True
            usdt_gross = _gross_up(usdt_net, fee)

        return {"weth_raw": weth_fill, "usdt_raw": usdt_gross,
                "sqrtP_new": sqrtP_new, "crossed": crossed, "tick_next": tick_next}

    # side == "bid": Selling WETH
    net_desired = _net_down(desired_weth_gross, fee)

    if token0_is_weth:
        # zero_for_one (WETH→USDT): token0 in
        capacity_net = get_amount0_delta(sqrtP_next, sqrtP, L)
        if net_desired <= capacity_net:
            usdt_out, sqrtP_new = _partial_fill_bid(L, sqrtP, net_desired)
            weth_fill_gross = desired_weth_gross
            crossed = False
        else:
            usdt_out = get_amount1_delta(sqrtP_next, sqrtP, L)
            sqrtP_new = sqrtP_next
            weth_fill_gross = _gross_up(capacity_net, fee)
            crossed = True
    else:
        # one_for_zero (WETH→USDT): token1 in
        capacity_net = get_amount1_delta(sqrtP, sqrtP_next, L)
        if net_desired <= capacity_net:
            sqrtP_new = sqrtP + (net_desired * Q96) // L
            if sqrtP_new > sqrtP_next:
                sqrtP_new = sqrtP_next
            usdt_out = get_amount0_delta(sqrtP, sqrtP_new, L)
            weth_fill_gross = desired_weth_gross
            crossed = False
        else:
            usdt_out = get_amount0_delta(sqrtP, sqrtP_next, L)
            sqrtP_new = sqrtP_next
            weth_fill_gross = _gross_up(capacity_net, fee)
            crossed = True

    return {"weth_raw": weth_fill_gross, "usdt_raw": usdt_out,
            "sqrtP_new": sqrtP_new, "crossed": crossed, "tick_next": tick_next}


def _cross_tick(rs: dict, tick_crossed: int) -> None:
    net = rs["tick_data"].get(tick_crossed, 0)
    if rs["zero_for_one"]:
        rs["L"] -= net
        rs["tick_idx"] -= 1
    else:
        rs["L"] += net
        rs["tick_idx"] += 1
    rs["current_tick"] = tick_crossed


def compute_vwap_across_pools(
    pool_states: List[PoolState],
    amount_weth: float,
    side: str,
    chunk_size: float = CHUNK_SIZE_WETH,
    quote_decimals: int = USDT_DECIMALS,
) -> Optional[Dict]:
    """
    切割法: compute VWAP for buying ('ask') or selling ('bid') amount_weth WETH
    across all pools, routing each chunk to the best marginal price.

    Returns dict with keys: vwap, total_usdt, alloc_detail
    Returns None if insufficient liquidity.
    """
    routing_states = [_make_routing_state(ps, side) for ps in pool_states]

    target_raw = int(amount_weth * 1e18)
    chunk_raw  = int(chunk_size  * 1e18)

    remaining_raw  = target_raw
    total_usdt_raw = 0
    alloc: Dict[str, Dict] = {
        rs["name"]: {"weth_raw": 0, "usdt_raw": 0, "fee": rs["fee"]}
        for rs in routing_states
    }

    while remaining_raw > 0:
        chunk_remaining = min(chunk_raw, remaining_raw)

        while chunk_remaining > 0:
            best = None
            for rs in routing_states:
                preview = _preview_chunk(rs, chunk_remaining, side)
                if not preview or preview["weth_raw"] <= 0:
                    continue
                eff_px = preview["usdt_raw"] / preview["weth_raw"]
                if best is None:
                    best = (eff_px, rs, preview)
                elif side == "ask" and eff_px < best[0]:   # cheapest USDT cost
                    best = (eff_px, rs, preview)
                elif side == "bid" and eff_px > best[0]:   # most USDT received
                    best = (eff_px, rs, preview)

            if best is None:
                return None  # no pool can fill

            _, rs, preview = best
            fill_weth  = preview["weth_raw"]
            fill_usdt  = preview["usdt_raw"]

            total_usdt_raw += fill_usdt
            alloc[rs["name"]]["weth_raw"] += fill_weth
            alloc[rs["name"]]["usdt_raw"] += fill_usdt

            rs["sqrtP"] = preview["sqrtP_new"]
            if preview["crossed"]:
                _cross_tick(rs, preview["tick_next"])

            chunk_remaining -= fill_weth
            remaining_raw   -= fill_weth

            if remaining_raw <= 0:
                break

    total_usdt = total_usdt_raw / (10 ** quote_decimals)
    vwap       = total_usdt / amount_weth if amount_weth > 0 else 0.0

    alloc_detail = {
        name: {
            "weth":     v["weth_raw"] / 1e18,
            "weth_raw": v["weth_raw"],          # exact integer, avoids float round-trip
            "usdt":     v["usdt_raw"] / (10 ** quote_decimals),
            "fee":      v["fee"],
            "pct":      v["weth_raw"] / target_raw * 100.0 if target_raw > 0 else 0.0,
        }
        for name, v in alloc.items()
    }

    return {"side": side, "amount_weth": amount_weth, "vwap": vwap,
            "total_usdt": total_usdt, "alloc_detail": alloc_detail}


def compute_vwap_single_pool(
    pool_state: PoolState,
    amount_weth: float,
    side: str,
    chunk_size: float = CHUNK_SIZE_WETH,
    quote_decimals: int = USDT_DECIMALS,
) -> Optional[Dict]:
    """
    Compute VWAP for buying ('ask') or selling ('bid') amount_weth WETH
    using one specific pool. This is used by the callback executor, whose
    first version can only trigger one Uniswap V3 pool.swap per transaction.
    """
    result = compute_vwap_across_pools(
        [pool_state],
        amount_weth,
        side,
        chunk_size,
        quote_decimals=quote_decimals,
    )
    if result is None:
        return None
    result["pool_name"] = pool_state.name
    result["pool_address"] = pool_state.address
    result["pool_fee"] = pool_state.fee
    result["token0_is_weth"] = pool_state.token0_is_weth
    return result


# ─── UniswapV3Monitor ─────────────────────────────────────────────────────────

class UniswapV3Monitor:
    """
    Maintains live state for 3 WETH/USDT Uniswap V3 pools.
    Swap events arrive via WebSocket and update sqrtPriceX96, tick, liquidity.
    Tick structure (initialized_ticks, tick_data) is fetched at startup and
    refreshed periodically (every TICK_REFRESH_INTERVAL seconds).
    """

    def __init__(
        self,
        rpc_http: str,
        rpc_ws: str,
        pools: Optional[List[dict]] = None,
        quote_address: str = USDT_ADDRESS,
        quote_symbol: str = "USDT",
        quote_decimals: int = USDT_DECIMALS,
    ):
        self._rpc_http = rpc_http
        self._rpc_ws   = rpc_ws
        self._w3       = Web3(Web3.HTTPProvider(rpc_http))
        self._pool_configs = pools or UNISWAP_POOLS
        self.quote_address = quote_address
        self.quote_symbol = quote_symbol
        self.quote_decimals = quote_decimals
        self._pools: Dict[str, PoolState] = {}  # checksum_address → PoolState
        self._lock = asyncio.Lock()

    # ── Initialization ────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        """Fetch initial pool state for all 3 pools (slot0, liquidity, tick structure)."""
        await self.refresh_full_state(reason="initialize")

    async def refresh_full_state(self, reason: str = "manual") -> None:
        """Fetch full pool state for all 3 pools and atomically replace the cache."""
        logger.info(f"Initializing Uniswap V3 pool states… reason={reason}")
        new_pools: Dict[str, PoolState] = {}
        for cfg in self._pool_configs:
            addr = cfg["address"]
            ps   = await asyncio.get_event_loop().run_in_executor(
                None, self._fetch_pool_state_sync, cfg
            )
            new_pools[addr] = ps
            logger.info(
                f"  [{cfg['name']}] tick={ps.current_tick} "
                f"price={ps.spot_price:.2f} {self.quote_symbol}/WETH "
                f"ticks={len(ps.initialized_ticks)}"
            )
        async with self._lock:
            self._pools = new_pools
        logger.info("Pool initialization complete.")

    def _fetch_pool_state_sync(self, cfg: dict) -> PoolState:
        addr         = cfg["address"]
        pool_contract = self._w3.eth.contract(address=addr, abi=_POOL_ABI)

        # slot0
        slot0_data = _eth_call(self._rpc_http, addr,
                               pool_contract.functions.slot0()._encode_transaction_data())
        raw = slot0_data[2:]
        sqrt_price_x96 = int(raw[0:64], 16)
        tick_raw       = int(raw[64:128], 16)
        current_tick   = tick_raw if tick_raw < (1 << 255) else tick_raw - (1 << 256)

        # liquidity
        liq_data   = _eth_call(self._rpc_http, addr,
                               pool_contract.functions.liquidity()._encode_transaction_data())
        liquidity  = int(liq_data[2:], 16)

        # token0
        t0_data    = _eth_call(self._rpc_http, addr,
                               pool_contract.functions.token0()._encode_transaction_data())
        token0     = Web3.to_checksum_address("0x" + t0_data[2:][-40:])
        token0_is_weth = token0.lower() == WETH_ADDRESS.lower()

        # tick structure
        init_ticks = _fetch_initialized_ticks(
            self._rpc_http, self._w3, addr, cfg["tick_spacing"], current_tick
        )
        tick_data  = _fetch_tick_liquidity_net(self._rpc_http, self._w3, addr, init_ticks)

        spot = sqrt_price_to_quote_per_weth(
            sqrt_price_x96,
            token0_is_weth,
            self.quote_decimals,
        )

        return PoolState(
            address=addr, fee=cfg["fee"], tick_spacing=cfg["tick_spacing"], name=cfg["name"],
            token0=token0, token0_is_weth=token0_is_weth,
            sqrt_price_x96=sqrt_price_x96, current_tick=current_tick, liquidity=liquidity,
            initialized_ticks=init_ticks, tick_data=tick_data,
            last_tick_refresh=time.time(), spot_price=spot,
        )

    def _fetch_light_pool_state_sync(self, cfg: dict) -> Tuple[int, int, int]:
        """Fetch only slot0 + active liquidity for one pool."""
        addr = cfg["address"]
        pool_contract = self._w3.eth.contract(address=addr, abi=_POOL_ABI)

        slot0_data = _eth_call(
            self._rpc_http, addr, pool_contract.functions.slot0()._encode_transaction_data()
        )
        raw = slot0_data[2:]
        sqrt_price_x96 = int(raw[0:64], 16)
        tick_raw = int(raw[64:128], 16)
        current_tick = tick_raw if tick_raw < (1 << 255) else tick_raw - (1 << 256)

        liq_data = _eth_call(
            self._rpc_http, addr, pool_contract.functions.liquidity()._encode_transaction_data()
        )
        liquidity = int(liq_data[2:], 16)
        return sqrt_price_x96, current_tick, liquidity

    async def refresh_light_state(self) -> None:
        """Refresh only price/tick/active liquidity; preserve initialized tick cache."""
        updates = []
        for cfg in self._pool_configs:
            addr = cfg["address"]
            if addr not in self._pools:
                continue
            sqrt_price_x96, current_tick, liquidity = await asyncio.get_event_loop().run_in_executor(
                None, self._fetch_light_pool_state_sync, cfg
            )
            updates.append((addr, sqrt_price_x96, current_tick, liquidity))

        async with self._lock:
            for addr, sqrt_price_x96, current_tick, liquidity in updates:
                ps = self._pools.get(addr)
                if ps is None:
                    continue
                ps.sqrt_price_x96 = sqrt_price_x96
                ps.current_tick = current_tick
                ps.liquidity = liquidity
                ps.spot_price = sqrt_price_to_quote_per_weth(
                    sqrt_price_x96,
                    ps.token0_is_weth,
                    self.quote_decimals,
                )

    # ── Swap event handler ────────────────────────────────────────────────────

    def _on_swap(self, pool_addr: str, sqrt_price_x96: int, tick: int, liquidity: int) -> None:
        ps = self._pools.get(pool_addr)
        if ps is None:
            return
        ps.sqrt_price_x96 = sqrt_price_x96
        ps.current_tick   = tick
        ps.liquidity      = liquidity
        ps.spot_price = sqrt_price_to_quote_per_weth(
            sqrt_price_x96,
            ps.token0_is_weth,
            self.quote_decimals,
        )

    @staticmethod
    def _decode_swap_log(log_data: str) -> Tuple[int, int, int]:
        """Decode Swap event data → (sqrtPriceX96, liquidity, tick)."""
        data  = bytes.fromhex(log_data[2:])
        # amount0 [0:32], amount1 [32:64], sqrtPriceX96 [64:96], liquidity [96:128], tick [128:160]
        sqrt_price = int.from_bytes(data[64:96],  "big")
        liquidity  = int.from_bytes(data[96:128], "big")
        tick_raw   = int.from_bytes(data[128:160], "big")
        tick       = tick_raw if tick_raw < (1 << 255) else tick_raw - (1 << 256)
        return sqrt_price, liquidity, tick

    # ── WebSocket subscription ────────────────────────────────────────────────

    async def subscribe_swaps(self) -> None:
        """
        Subscribe to Swap events for all 3 pools via WebSocket.
        Reconnects automatically on disconnect.
        Also triggers periodic tick structure refresh.
        """
        pool_addresses = list(self._pools.keys())
        logger.info(f"Starting WebSocket subscription for {len(pool_addresses)} pools…")

        while True:
            try:
                await self._ws_loop(pool_addresses)
            except Exception as e:
                logger.warning(f"WebSocket disconnected ({e}), reconnecting in 2s…")
                await asyncio.sleep(2)

    async def _ws_loop(self, pool_addresses: List[str]) -> None:
        async with websockets.connect(self._rpc_ws, ping_interval=20) as ws:
            # Subscribe to Swap logs for each pool
            for i, addr in enumerate(pool_addresses):
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": i + 1,
                    "method": "eth_subscribe",
                    "params": ["logs", {"address": addr, "topics": [SWAP_TOPIC]}],
                }))
            # Consume subscription confirmations
            for _ in pool_addresses:
                await ws.recv()
            logger.info("WebSocket subscribed to all pool Swap events.")

            last_refresh = time.time()

            async for raw_msg in ws:
                msg = json.loads(raw_msg)
                if msg.get("method") != "eth_subscription":
                    continue

                log = msg["params"]["result"]
                pool_addr_raw = log.get("address", "")
                pool_addr     = Web3.to_checksum_address(pool_addr_raw)

                try:
                    sqrt_price, liquidity, tick = self._decode_swap_log(log["data"])
                    async with self._lock:
                        self._on_swap(pool_addr, sqrt_price, tick, liquidity)
                except Exception as e:
                    logger.debug(f"Swap decode error: {e}")

                # Periodic tick structure refresh
                now = time.time()
                if now - last_refresh > TICK_REFRESH_INTERVAL:
                    last_refresh = now
                    asyncio.create_task(self._refresh_tick_structure())

    async def _refresh_tick_structure(self) -> None:
        """Re-fetch initialized ticks and liquidityNet for all pools."""
        logger.info("Refreshing tick structure…")
        for cfg in self._pool_configs:
            addr = cfg["address"]
            ps   = self._pools.get(addr)
            if ps is None:
                continue
            try:
                new_ticks = await asyncio.get_event_loop().run_in_executor(
                    None, _fetch_initialized_ticks,
                    self._rpc_http, self._w3, addr, cfg["tick_spacing"], ps.current_tick
                )
                new_td = await asyncio.get_event_loop().run_in_executor(
                    None, _fetch_tick_liquidity_net,
                    self._rpc_http, self._w3, addr, new_ticks
                )
                async with self._lock:
                    ps.initialized_ticks  = new_ticks
                    ps.tick_data          = new_td
                    ps.last_tick_refresh  = time.time()
                logger.info(f"  [{cfg['name']}] refreshed {len(new_ticks)} ticks")
            except Exception as e:
                logger.warning(f"Tick refresh failed for {cfg['name']}: {e}")

    # ── Public query interface ─────────────────────────────────────────────────

    def get_vwap(self, amount_weth: float, side: str) -> Optional[Dict]:
        """
        Compute VWAP for buying ('ask') or selling ('bid') amount_weth WETH
        across all 3 pools using 切割法.

        Returns dict: {side, amount_weth, vwap, total_usdt, alloc_detail}
        Returns None if insufficient liquidity.
        """
        pools = list(self._pools.values())
        if not pools:
            return None
        return compute_vwap_across_pools(
            pools,
            amount_weth,
            side,
            quote_decimals=self.quote_decimals,
        )

    def get_vwap_for_pool(
        self,
        pool_name_or_address: str,
        amount_weth: float,
        side: str,
    ) -> Optional[Dict]:
        """Compute VWAP against one configured pool by name ("0.05%") or address."""
        ps = self.get_pool_state(pool_name_or_address)
        if ps is None:
            return None
        return compute_vwap_single_pool(
            ps,
            amount_weth,
            side,
            quote_decimals=self.quote_decimals,
        )

    def get_pool_state(self, pool_name_or_address: str) -> Optional[PoolState]:
        needle = pool_name_or_address.lower()
        for ps in self._pools.values():
            if ps.name.lower() == needle or ps.address.lower() == needle:
                return ps
        return None

    def get_spot_price(self) -> float:
        """Mid-price from the most liquid pool (highest current_liquidity)."""
        if not self._pools:
            return 0.0
        best = max(self._pools.values(), key=lambda ps: ps.liquidity)
        return best.spot_price

    def is_ready(self) -> bool:
        return len(self._pools) == len(self._pool_configs)

    def pool_summary(self) -> List[Dict]:
        return [
            {"name": ps.name, "price": ps.spot_price, "tick": ps.current_tick,
             "liquidity": ps.liquidity}
            for ps in self._pools.values()
        ]
