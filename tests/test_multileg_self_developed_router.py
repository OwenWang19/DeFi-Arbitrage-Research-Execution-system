from __future__ import annotations

import time
import unittest

from feeds.native_rfq import FirmQuote
from feeds.uniswap_v3_pool import PoolState, tick_to_sqrt_price_x96
from optimizer.multileg_self_developed_router import (
    LitePsmState,
    SelfDevelopedScanPoint,
    SelfDevelopedWethUsdcRouter,
    firm_quote_point_from_native,
    refine_sizes_around_best,
)


def _pool(name: str, tick: int, liquidity: int, fee: int, width: int = 100) -> PoolState:
    return PoolState(
        address="0x" + "11" * 20,
        fee=fee,
        tick_spacing=10,
        name=name,
        token0="0x" + "22" * 20,
        token0_is_weth=False,
        sqrt_price_x96=tick_to_sqrt_price_x96(tick),
        current_tick=tick,
        liquidity=liquidity,
        initialized_ticks=[tick - width, tick + width],
        tick_data={tick - width: liquidity, tick + width: -liquidity},
        spot_price=0.0,
    )


def _router(psm_cap_usdc: float = 10_000_000.0) -> SelfDevelopedWethUsdcRouter:
    base_tick = 195_000
    liquidity = 10**17
    usdc_pools = [
        _pool("u-usdc-005", base_tick, liquidity, 500),
        _pool("u-usdc-030", base_tick + 20, liquidity * 2, 3000),
    ]
    dai_tick = base_tick - 276_324
    dai_pools = [
        _pool("dai-psm-001", dai_tick + 40, liquidity * 10**6, 100),
    ]
    psm = LitePsmState(
        address="0x" + "33" * 20,
        gem="0x" + "44" * 20,
        pocket="0x" + "55" * 20,
        tout_wad=0,
        usdc_cap_raw=int(psm_cap_usdc * 10**6),
        block_number=1,
    )
    return SelfDevelopedWethUsdcRouter(usdc_pools, dai_pools, psm, chunk_size_weth=0.1)


class SelfDevelopedRouterTest(unittest.TestCase):
    def test_virtual_dai_psm_path_participates_in_split(self):
        router = _router()
        quote = router.quote_weth_to_usdc(20.0)

        self.assertIsNotNone(quote)
        self.assertTrue(quote.ok, quote.reject_reason)
        self.assertAlmostEqual(quote.weth_in, 20.0, places=12)
        routes = {leg.route for leg in quote.legs}
        self.assertIn("direct_usdc", routes)
        self.assertIn("dai_psm", routes)
        self.assertGreater(sum(leg.dai_out for leg in quote.legs), 0.0)
        self.assertGreater(quote.usdc_out, 0.0)

    def test_refine_sizes_choose_more_promising_side(self):
        coarse = [
            SelfDevelopedScanPoint(phase="coarse", target_weth=15.0, ok=True, profit_usdc_no_gas=8.0),
            SelfDevelopedScanPoint(phase="coarse", target_weth=20.0, ok=True, profit_usdc_no_gas=10.0),
            SelfDevelopedScanPoint(phase="coarse", target_weth=25.0, ok=True, profit_usdc_no_gas=4.0),
        ]
        sizes = refine_sizes_around_best(coarse, coarse[1], refine_max_points=20)

        self.assertEqual(len(sizes), 21)
        self.assertEqual(sizes[0], 15.0)
        self.assertEqual(sizes[-1], 20.0)
        self.assertAlmostEqual(sizes[1] - sizes[0], 0.25)

    def test_firm_quote_reprices_actual_weth_amount_out(self):
        router = _router()
        fq = FirmQuote(
            token_in="USDC",
            token_out="WETH",
            amount_in_raw=65_000 * 10**6,
            amount_out_raw=int(20.5 * 10**18),
            amount_in_human=65_000.0,
            amount_out_human=20.5,
            router="0x" + "66" * 20,
            calldata="0x12345678",
            value=0,
            expiry=int(time.time()) + 10,
            fetched_at=time.time(),
            raw={},
        )
        point = firm_quote_point_from_native(fq, router, requested_target_weth=20.0)

        self.assertIsNotNone(point)
        self.assertAlmostEqual(point.amount_out_weth, 20.5)
        self.assertAlmostEqual(point.router_quote.weth_in, 20.5, places=12)
        self.assertAlmostEqual(
            point.profit_usdc_no_gas,
            point.router_quote.usdc_out - 65_000.0,
            places=6,
        )


if __name__ == "__main__":
    unittest.main()
