"""Self-developed WETH->USDC router for the multi-leg Native-first shadow line.

This module is intentionally shadow-only. It prices the OKX replacement leg:

    WETH -> split across virtual WETH/USDC venues -> USDC

The first venue set is deliberately narrow:

* three direct Uni V3 USDC/WETH pools;
* three Uni V3 DAI/WETH pools followed by Maker/Sky LitePSM DAI->USDC.

The DAI/PSM path is modeled as a virtual WETH->USDC pool. When LitePSM has
zero fee and enough USDC pocket balance, that virtual pool is effectively a
DAI/WETH pool normalized into USDC units.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from web3 import Web3

from config.settings import (
    ETH_RPC_HTTP,
    USDC_ADDRESS,
    USDC_DECIMALS,
    WETH_DECIMALS,
)
from feeds.native_rfq import FirmQuote, NativeRFQClient
from feeds.uniswap_v3_pool import (
    PoolState,
    _cross_tick,
    _make_routing_state,
    _preview_chunk,
)

WAD = 10**18
DAI_ADDRESS = Web3.to_checksum_address("0x6B175474E89094C44Da98b954EedeAC495271d0F")
LITE_PSM_USDC = Web3.to_checksum_address("0xf6e72Db5454dd049d0788e411b06CfAF16853042")

SELF_DEVELOPED_WETH_GRID: list[float] = [
    0.2,
    1.0,
    5.0,
    10.0,
    15.0,
    20.0,
    25.0,
    30.0,
    40.0,
    50.0,
    60.0,
    70.0,
    80.0,
    90.0,
    100.0,
]
SELF_DEVELOPED_REFINE_MAX_POINTS = 20
SELF_DEVELOPED_DEFAULT_CHUNK_WETH = 0.1

SELF_DEVELOPED_USDC_WETH_POOLS: list[dict] = [
    {
        "address": Web3.to_checksum_address("0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640"),
        "fee": 500,
        "tick_spacing": 10,
        "name": "selfdev USDC/WETH 0.05%",
    },
    {
        "address": Web3.to_checksum_address("0x8ad599c3A0ff1De082011EFDDc58f1908eb6e6D8"),
        "fee": 3000,
        "tick_spacing": 60,
        "name": "selfdev USDC/WETH 0.3%",
    },
    {
        "address": Web3.to_checksum_address("0xe0554a476A092703abdB3Ef35c80e0D76d32939F"),
        "fee": 100,
        "tick_spacing": 1,
        "name": "selfdev USDC/WETH 0.01%",
    },
]

SELF_DEVELOPED_DAI_WETH_POOLS: list[dict] = [
    {
        "address": Web3.to_checksum_address("0x60594A405d53811d3BC4766596EFD80fd545A270"),
        "fee": 500,
        "tick_spacing": 10,
        "name": "selfdev DAI/WETH 0.05% -> LitePSM",
    },
    {
        "address": Web3.to_checksum_address("0x769dB46f39c42ee7ad5F71f4167c47eDd281e767"),
        "fee": 3000,
        "tick_spacing": 60,
        "name": "selfdev DAI/WETH 0.3% -> LitePSM",
    },
    {
        "address": Web3.to_checksum_address("0xc2e9F25Be6257c210d7Adf0D4Cd6E3E881bA25f8"),
        "fee": 100,
        "tick_spacing": 1,
        "name": "selfdev DAI/WETH 0.01% -> LitePSM",
    },
]

ABI_LITE_PSM = [
    {"inputs": [], "name": "tout", "outputs": [{"type": "uint256"}], "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "gem", "outputs": [{"type": "address"}], "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "pocket", "outputs": [{"type": "address"}], "stateMutability": "view", "type": "function"},
]
ABI_ERC20_BALANCE = [
    {
        "inputs": [{"name": "account", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    }
]


@dataclass
class LitePsmState:
    address: str
    gem: str
    pocket: str
    tout_wad: int
    usdc_cap_raw: int
    block_number: int

    @property
    def usdc_cap(self) -> float:
        return self.usdc_cap_raw / 10**USDC_DECIMALS

    @property
    def rate_usdc_per_dai(self) -> float:
        return WAD / (WAD + self.tout_wad) if self.tout_wad >= 0 else 0.0


@dataclass
class SelfDevelopedRouterLeg:
    venue: str
    route: str
    pool_address: str
    fee: int
    zero_for_one: bool
    weth_in_raw: int
    usdc_out_raw: int
    dai_out_raw: int = 0

    @property
    def weth_in(self) -> float:
        return self.weth_in_raw / 10**WETH_DECIMALS

    @property
    def usdc_out(self) -> float:
        return self.usdc_out_raw / 10**USDC_DECIMALS

    @property
    def dai_out(self) -> float:
        return self.dai_out_raw / 10**18

    def to_dict(self, total_weth_raw: int) -> dict:
        return {
            "venue": self.venue,
            "route": self.route,
            "pool_address": self.pool_address,
            "fee": self.fee,
            "zero_for_one": self.zero_for_one,
            "weth_in_raw": self.weth_in_raw,
            "weth_in": self.weth_in,
            "usdc_out_raw": self.usdc_out_raw,
            "usdc_out": self.usdc_out,
            "dai_out_raw": self.dai_out_raw,
            "dai_out": self.dai_out,
            "pct": self.weth_in_raw / total_weth_raw * 100.0 if total_weth_raw > 0 else 0.0,
            "token_flow": "WETH->USDC" if self.route == "direct_usdc" else "WETH->DAI->LitePSM->USDC",
        }


@dataclass
class SelfDevelopedRouterQuote:
    weth_in_raw: int
    usdc_out_raw: int
    legs: list[SelfDevelopedRouterLeg]
    psm_usdc_cap_start_raw: int
    psm_usdc_cap_left_raw: int
    chunk_size_weth: float
    reject_reason: str = ""

    @property
    def ok(self) -> bool:
        return not self.reject_reason and self.weth_in_raw > 0

    @property
    def weth_in(self) -> float:
        return self.weth_in_raw / 10**WETH_DECIMALS

    @property
    def usdc_out(self) -> float:
        return self.usdc_out_raw / 10**USDC_DECIMALS

    @property
    def vwap_usdc_per_weth(self) -> float:
        return self.usdc_out / self.weth_in if self.weth_in > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "reject_reason": self.reject_reason,
            "weth_in_raw": self.weth_in_raw,
            "weth_in": self.weth_in,
            "usdc_out_raw": self.usdc_out_raw,
            "usdc_out": self.usdc_out,
            "vwap_usdc_per_weth": self.vwap_usdc_per_weth,
            "chunk_size_weth": self.chunk_size_weth,
            "psm_usdc_cap_start_raw": self.psm_usdc_cap_start_raw,
            "psm_usdc_cap_left_raw": self.psm_usdc_cap_left_raw,
            "psm_usdc_cap_start": self.psm_usdc_cap_start_raw / 10**USDC_DECIMALS,
            "psm_usdc_cap_left": self.psm_usdc_cap_left_raw / 10**USDC_DECIMALS,
            "legs": [leg.to_dict(self.weth_in_raw) for leg in self.legs],
        }


@dataclass
class SelfDevelopedScanPoint:
    phase: str
    target_weth: float
    native_usdc_in_raw: int = 0
    native_usdc_in: float = 0.0
    native_vwap_usdc_per_weth: float = 0.0
    router_quote: Optional[SelfDevelopedRouterQuote] = None
    profit_usdc_no_gas: float = 0.0
    ok: bool = False
    reject_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "phase": self.phase,
            "target_weth": self.target_weth,
            "ok": self.ok,
            "reject_reason": self.reject_reason,
            "native_usdc_in_raw": self.native_usdc_in_raw,
            "native_usdc_in": self.native_usdc_in,
            "native_vwap_usdc_per_weth": self.native_vwap_usdc_per_weth,
            "router_usdc_out": self.router_quote.usdc_out if self.router_quote else 0.0,
            "router_usdc_out_raw": self.router_quote.usdc_out_raw if self.router_quote else 0,
            "router_vwap_usdc_per_weth": self.router_quote.vwap_usdc_per_weth if self.router_quote else 0.0,
            "profit_usdc_no_gas": self.profit_usdc_no_gas,
            "legs": [leg.to_dict(self.router_quote.weth_in_raw) for leg in self.router_quote.legs]
            if self.router_quote
            else [],
        }


@dataclass
class SelfDevelopedFirmQuotePoint:
    requested_target_weth: float
    amount_in_raw: int
    amount_out_raw: int
    amount_in_usdc: float
    amount_out_weth: float
    router_quote: SelfDevelopedRouterQuote
    profit_usdc_no_gas: float
    router: str
    value_wei: int
    expiry: int
    fetched_at: float
    calldata_selector: str = ""
    calldata_bytes: int = 0

    def to_dict(self) -> dict:
        return {
            "requested_target_weth": self.requested_target_weth,
            "amount_in_raw": self.amount_in_raw,
            "amount_out_raw": self.amount_out_raw,
            "amount_in_usdc": self.amount_in_usdc,
            "amount_out_weth": self.amount_out_weth,
            "router": self.router,
            "value_wei": self.value_wei,
            "expiry": self.expiry,
            "fetched_at": self.fetched_at,
            "calldata_selector": self.calldata_selector,
            "calldata_bytes": self.calldata_bytes,
            "router_usdc_out": self.router_quote.usdc_out,
            "router_usdc_out_raw": self.router_quote.usdc_out_raw,
            "router_vwap_usdc_per_weth": self.router_quote.vwap_usdc_per_weth,
            "profit_usdc_no_gas": self.profit_usdc_no_gas,
            "legs": [leg.to_dict(self.router_quote.weth_in_raw) for leg in self.router_quote.legs],
        }


@dataclass
class SelfDevelopedScanResult:
    coarse_points: list[SelfDevelopedScanPoint]
    refine_points: list[SelfDevelopedScanPoint]
    best_point: Optional[SelfDevelopedScanPoint]
    firm_quote_point: Optional[SelfDevelopedFirmQuotePoint] = None
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "metadata": self.metadata,
            "best_point": self.best_point.to_dict() if self.best_point else None,
            "firm_quote_point": self.firm_quote_point.to_dict() if self.firm_quote_point else None,
            "coarse_points": [p.to_dict() for p in self.coarse_points],
            "refine_points": [p.to_dict() for p in self.refine_points],
        }


@dataclass
class _VirtualVenue:
    name: str
    route: str
    pool: PoolState
    quote_decimals: int
    rs: dict


def load_lite_psm_state(
    rpc_url: str = ETH_RPC_HTTP,
    psm_address: str = LITE_PSM_USDC,
    block_identifier: int | str = "latest",
) -> LitePsmState:
    w3 = Web3(Web3.HTTPProvider(rpc_url))
    psm = w3.eth.contract(address=Web3.to_checksum_address(psm_address), abi=ABI_LITE_PSM)
    block_number = w3.eth.block_number if block_identifier == "latest" else int(block_identifier)
    tout = int(psm.functions.tout().call(block_identifier=block_identifier))
    gem = Web3.to_checksum_address(psm.functions.gem().call(block_identifier=block_identifier))
    try:
        pocket = Web3.to_checksum_address(psm.functions.pocket().call(block_identifier=block_identifier))
    except Exception:
        pocket = Web3.to_checksum_address(psm_address)
    usdc = w3.eth.contract(address=gem, abi=ABI_ERC20_BALANCE)
    cap_raw = int(usdc.functions.balanceOf(pocket).call(block_identifier=block_identifier))
    return LitePsmState(
        address=Web3.to_checksum_address(psm_address),
        gem=gem,
        pocket=pocket,
        tout_wad=tout,
        usdc_cap_raw=cap_raw,
        block_number=block_number,
    )


def _dai_raw_to_usdc_raw(dai_raw: int, psm: LitePsmState) -> int:
    if dai_raw <= 0:
        return 0
    dai_after_fee_raw = dai_raw * WAD // (WAD + max(0, psm.tout_wad))
    return dai_after_fee_raw // 10**12


class SelfDevelopedWethUsdcRouter:
    """Chunked split router over direct USDC pools and DAI/LitePSM virtual pools."""

    def __init__(
        self,
        usdc_pools: Sequence[PoolState],
        dai_pools: Sequence[PoolState],
        psm: LitePsmState,
        chunk_size_weth: float = SELF_DEVELOPED_DEFAULT_CHUNK_WETH,
    ):
        self.usdc_pools = list(usdc_pools)
        self.dai_pools = list(dai_pools)
        self.psm = psm
        self.chunk_size_weth = max(float(chunk_size_weth), 0.000001)

    def quote_weth_to_usdc(self, amount_weth: float) -> Optional[SelfDevelopedRouterQuote]:
        target_raw = int(amount_weth * 10**WETH_DECIMALS)
        if target_raw <= 0:
            return SelfDevelopedRouterQuote(
                weth_in_raw=0,
                usdc_out_raw=0,
                legs=[],
                psm_usdc_cap_start_raw=self.psm.usdc_cap_raw,
                psm_usdc_cap_left_raw=self.psm.usdc_cap_raw,
                chunk_size_weth=self.chunk_size_weth,
                reject_reason="zero_weth",
            )

        venues = self._build_venues()
        chunk_raw = max(1, int(self.chunk_size_weth * 10**WETH_DECIMALS))
        remaining_raw = target_raw
        total_usdc_raw = 0
        psm_left_raw = self.psm.usdc_cap_raw
        alloc: dict[str, dict] = {
            v.name: {
                "venue": v,
                "weth_raw": 0,
                "usdc_raw": 0,
                "dai_raw": 0,
            }
            for v in venues
        }

        while remaining_raw > 0:
            chunk_remaining = min(chunk_raw, remaining_raw)
            while chunk_remaining > 0:
                best = None
                for venue in venues:
                    preview = self._preview_virtual(venue, chunk_remaining, psm_left_raw)
                    if preview is None or preview["weth_raw"] <= 0 or preview["usdc_raw"] <= 0:
                        continue
                    eff_px = preview["usdc_raw"] / preview["weth_raw"]
                    if best is None or eff_px > best[0]:
                        best = (eff_px, venue, preview)

                if best is None:
                    return SelfDevelopedRouterQuote(
                        weth_in_raw=target_raw - remaining_raw,
                        usdc_out_raw=total_usdc_raw,
                        legs=self._legs_from_alloc(alloc),
                        psm_usdc_cap_start_raw=self.psm.usdc_cap_raw,
                        psm_usdc_cap_left_raw=psm_left_raw,
                        chunk_size_weth=self.chunk_size_weth,
                        reject_reason="insufficient_virtual_pool_liquidity",
                    )

                _, venue, preview = best
                fill_weth = int(preview["weth_raw"])
                fill_usdc = int(preview["usdc_raw"])
                fill_dai = int(preview.get("dai_raw", 0) or 0)

                total_usdc_raw += fill_usdc
                alloc[venue.name]["weth_raw"] += fill_weth
                alloc[venue.name]["usdc_raw"] += fill_usdc
                alloc[venue.name]["dai_raw"] += fill_dai
                if venue.route == "dai_psm":
                    psm_left_raw = max(0, psm_left_raw - fill_usdc)

                venue.rs["sqrtP"] = preview["sqrtP_new"]
                if preview["crossed"]:
                    _cross_tick(venue.rs, preview["tick_next"])

                chunk_remaining -= fill_weth
                remaining_raw -= fill_weth
                if remaining_raw <= 0:
                    break

        return SelfDevelopedRouterQuote(
            weth_in_raw=target_raw,
            usdc_out_raw=total_usdc_raw,
            legs=self._legs_from_alloc(alloc),
            psm_usdc_cap_start_raw=self.psm.usdc_cap_raw,
            psm_usdc_cap_left_raw=psm_left_raw,
            chunk_size_weth=self.chunk_size_weth,
        )

    def _build_venues(self) -> list[_VirtualVenue]:
        venues: list[_VirtualVenue] = []
        for ps in self.usdc_pools:
            venues.append(
                _VirtualVenue(
                    name=ps.name,
                    route="direct_usdc",
                    pool=ps,
                    quote_decimals=USDC_DECIMALS,
                    rs=_make_routing_state(ps, "bid"),
                )
            )
        for ps in self.dai_pools:
            venues.append(
                _VirtualVenue(
                    name=ps.name,
                    route="dai_psm",
                    pool=ps,
                    quote_decimals=18,
                    rs=_make_routing_state(ps, "bid"),
                )
            )
        return venues

    def _preview_virtual(self, venue: _VirtualVenue, desired_weth_raw: int, psm_left_raw: int) -> Optional[dict]:
        preview = _preview_chunk(venue.rs, desired_weth_raw, "bid")
        if not preview:
            return None
        return self._convert_preview(venue, preview, psm_left_raw)

    def _convert_preview(self, venue: _VirtualVenue, preview: dict, psm_left_raw: int) -> Optional[dict]:
        if venue.route == "direct_usdc":
            out = dict(preview)
            out["usdc_raw"] = int(preview["usdt_raw"])
            out["dai_raw"] = 0
            return out

        dai_raw = int(preview["usdt_raw"])
        usdc_raw = _dai_raw_to_usdc_raw(dai_raw, self.psm)
        if usdc_raw <= psm_left_raw:
            out = dict(preview)
            out["usdc_raw"] = usdc_raw
            out["dai_raw"] = dai_raw
            return out
        if psm_left_raw <= 0:
            return None
        return self._cap_dai_preview_to_psm(venue, int(preview["weth_raw"]), psm_left_raw)

    def _cap_dai_preview_to_psm(self, venue: _VirtualVenue, hi_weth_raw: int, psm_left_raw: int) -> Optional[dict]:
        lo = 1
        hi = max(1, hi_weth_raw)
        best: Optional[dict] = None
        while lo <= hi:
            mid = (lo + hi) // 2
            preview = _preview_chunk(venue.rs, mid, "bid")
            if not preview or preview["weth_raw"] <= 0:
                hi = mid - 1
                continue
            dai_raw = int(preview["usdt_raw"])
            usdc_raw = _dai_raw_to_usdc_raw(dai_raw, self.psm)
            if 0 < usdc_raw <= psm_left_raw:
                out = dict(preview)
                out["usdc_raw"] = usdc_raw
                out["dai_raw"] = dai_raw
                best = out
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    @staticmethod
    def _legs_from_alloc(alloc: dict[str, dict]) -> list[SelfDevelopedRouterLeg]:
        legs: list[SelfDevelopedRouterLeg] = []
        for item in alloc.values():
            weth_raw = int(item["weth_raw"])
            usdc_raw = int(item["usdc_raw"])
            if weth_raw <= 0 or usdc_raw <= 0:
                continue
            venue: _VirtualVenue = item["venue"]
            legs.append(
                SelfDevelopedRouterLeg(
                    venue=venue.name,
                    route=venue.route,
                    pool_address=venue.pool.address,
                    fee=venue.pool.fee,
                    zero_for_one=bool(venue.rs["zero_for_one"]),
                    weth_in_raw=weth_raw,
                    usdc_out_raw=usdc_raw,
                    dai_out_raw=int(item["dai_raw"]),
                )
            )
        return sorted(legs, key=lambda x: x.weth_in_raw, reverse=True)


def native_usdc_for_target_weth(native: NativeRFQClient, target_weth: float) -> Optional[dict]:
    if hasattr(native, "get_vwap"):
        res = native.get_vwap(target_weth, "ask")
    else:
        res = None
    if res:
        usdc_in = float(res["total_usdt"])
        vwap = float(res["vwap"])
    else:
        raw = native.compute_buy_weth_vwap(target_weth)
        if not raw:
            return None
        usdc_in, vwap = float(raw[0]), float(raw[1])
    if usdc_in <= 0:
        return None
    return {
        "target_weth": target_weth,
        "usdc_in": usdc_in,
        "usdc_in_raw": int(usdc_in * 10**USDC_DECIMALS),
        "vwap_usdc_per_weth": vwap,
    }


def quote_native_first_point(
    native: NativeRFQClient,
    router: SelfDevelopedWethUsdcRouter,
    target_weth: float,
    phase: str,
) -> SelfDevelopedScanPoint:
    native_est = native_usdc_for_target_weth(native, target_weth)
    if native_est is None:
        return SelfDevelopedScanPoint(
            phase=phase,
            target_weth=target_weth,
            ok=False,
            reject_reason="native_no_liquidity",
        )
    router_quote = router.quote_weth_to_usdc(target_weth)
    if router_quote is None or not router_quote.ok:
        return SelfDevelopedScanPoint(
            phase=phase,
            target_weth=target_weth,
            native_usdc_in_raw=native_est["usdc_in_raw"],
            native_usdc_in=native_est["usdc_in"],
            native_vwap_usdc_per_weth=native_est["vwap_usdc_per_weth"],
            router_quote=router_quote,
            ok=False,
            reject_reason=router_quote.reject_reason if router_quote else "router_no_quote",
        )
    profit = router_quote.usdc_out - native_est["usdc_in"]
    return SelfDevelopedScanPoint(
        phase=phase,
        target_weth=target_weth,
        native_usdc_in_raw=native_est["usdc_in_raw"],
        native_usdc_in=native_est["usdc_in"],
        native_vwap_usdc_per_weth=native_est["vwap_usdc_per_weth"],
        router_quote=router_quote,
        profit_usdc_no_gas=profit,
        ok=True,
    )


def refine_sizes_around_best(
    coarse_points: Sequence[SelfDevelopedScanPoint],
    best: Optional[SelfDevelopedScanPoint],
    refine_max_points: int = SELF_DEVELOPED_REFINE_MAX_POINTS,
) -> list[float]:
    if best is None or len(coarse_points) < 2:
        return []
    best_idx = next((i for i, p in enumerate(coarse_points) if p.target_weth == best.target_weth), None)
    if best_idx is None:
        return []
    left = coarse_points[best_idx - 1] if best_idx > 0 else None
    right = coarse_points[best_idx + 1] if best_idx < len(coarse_points) - 1 else None
    if left is None and right is None:
        return []

    if left is None:
        low, high = best.target_weth, right.target_weth
    elif right is None:
        low, high = left.target_weth, best.target_weth
    else:
        left_profit = left.profit_usdc_no_gas if left.ok else float("-inf")
        right_profit = right.profit_usdc_no_gas if right.ok else float("-inf")
        if left_profit >= right_profit:
            low, high = left.target_weth, best.target_weth
        else:
            low, high = best.target_weth, right.target_weth

    if high <= low:
        return []
    steps = max(1, int(refine_max_points))
    step = (high - low) / steps
    return [round(low + i * step, 10) for i in range(steps + 1)]


def scan_native_first_self_developed(
    native: NativeRFQClient,
    router: SelfDevelopedWethUsdcRouter,
    grid: Sequence[float] = SELF_DEVELOPED_WETH_GRID,
    refine_max_points: int = SELF_DEVELOPED_REFINE_MAX_POINTS,
) -> SelfDevelopedScanResult:
    coarse = [quote_native_first_point(native, router, float(size), "coarse") for size in grid]
    valid = [p for p in coarse if p.ok]
    best = max(valid, key=lambda p: p.profit_usdc_no_gas) if valid else None

    refine_sizes = refine_sizes_around_best(coarse, best, refine_max_points)
    refine = [quote_native_first_point(native, router, float(size), "refine") for size in refine_sizes]
    refined_valid = [p for p in refine if p.ok]
    if refined_valid:
        refined_best = max(refined_valid, key=lambda p: p.profit_usdc_no_gas)
        if best is None or refined_best.profit_usdc_no_gas > best.profit_usdc_no_gas:
            best = refined_best

    return SelfDevelopedScanResult(
        coarse_points=coarse,
        refine_points=refine,
        best_point=best,
        metadata={
            "router": "self-developed",
            "grid": list(grid),
            "refine_max_points": refine_max_points,
            "profit_model": "no_gas_no_bribe",
        },
    )


def firm_quote_point_from_native(
    firm_quote: FirmQuote,
    router: SelfDevelopedWethUsdcRouter,
    requested_target_weth: float,
) -> Optional[SelfDevelopedFirmQuotePoint]:
    actual_weth = firm_quote.amount_out_raw / 10**WETH_DECIMALS
    router_quote = router.quote_weth_to_usdc(actual_weth)
    if router_quote is None or not router_quote.ok:
        return None
    profit = router_quote.usdc_out - firm_quote.amount_in_human
    calldata = firm_quote.calldata or ""
    selector = calldata[:10] if calldata.startswith("0x") and len(calldata) >= 10 else ""
    return SelfDevelopedFirmQuotePoint(
        requested_target_weth=requested_target_weth,
        amount_in_raw=firm_quote.amount_in_raw,
        amount_out_raw=firm_quote.amount_out_raw,
        amount_in_usdc=firm_quote.amount_in_human,
        amount_out_weth=firm_quote.amount_out_human,
        router_quote=router_quote,
        profit_usdc_no_gas=profit,
        router=firm_quote.router,
        value_wei=firm_quote.value,
        expiry=firm_quote.expiry,
        fetched_at=firm_quote.fetched_at,
        calldata_selector=selector,
        calldata_bytes=(len(calldata) - 2) // 2 if calldata.startswith("0x") else len(calldata) // 2,
    )
