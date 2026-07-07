import asyncio
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace

from optimizer.multileg_morpho_native_detector import (
    Candidate,
    GasModel,
    LegQuote,
    MultiLegDetector,
    NativeQuoteAdapter,
    QuoteAdapter,
    TOKENS,
    Valuation,
    _LiveAggregatorAdapter,
    _LivePsmAdapter,
    _LiveUniV3Adapter,
    _candidate_row,
    _route_contains_denied_dex,
    write_diagnostics,
    write_shape_summary,
)


class MultiLegMorphoNativeDetectorTest(unittest.TestCase):
    def test_aggregator_adapter_selects_best_executable_swap(self):
        class FakeProvider:
            def __init__(self, name, amount_out):
                self.name = name
                self.amount_out = amount_out

            async def swap_exact_in(self, src, dst, amount_raw, taker, slippage_bps, disable_estimate):
                self.last = (src, dst, amount_raw, taker, slippage_bps, disable_estimate)
                return SimpleNamespace(
                    provider=self.name,
                    src=src,
                    dst=dst,
                    amount_raw=amount_raw,
                    dst_amount_raw=self.amount_out,
                    router="0x111111125421cA6dc452d289314280a0f8842A65",
                    calldata="0xabcdef01",
                    value=0,
                    approval_spender="0x111111125421cA6dc452d289314280a0f8842A65",
                    gas=123456,
                    protocols=[{"name": "UniswapV3"}],
                    unsupported_reason="",
                )

        adapter = _LiveAggregatorAdapter(
            [FakeProvider("slow", 999_000000), FakeProvider("best", 1_001_000000)],
            slippage_bps=17,
            floor_buffer_bps=3,
        )
        quote = asyncio.run(adapter.quote_exact_in("USDT", "USDC", 1_000_000000, "0x0000000000000000000000000000000000000001"))

        self.assertTrue(quote.ok, quote.disabled_reason)
        self.assertEqual(quote.venue, "DexAggregator")
        self.assertEqual(quote.amount_out_raw, 1_001_000000 * (10_000 - 20) // 10_000)
        self.assertEqual(quote.extra["quoted_amount_out_raw"], 1_001_000000)
        self.assertEqual(quote.extra["executable_amount_out_raw"], quote.amount_out_raw)
        self.assertEqual(quote.extra["slippage_bps"], 17)
        self.assertEqual(quote.extra["floor_buffer_bps"], 3)
        self.assertEqual(quote.extra["floor_total_bps"], 20)
        self.assertEqual(quote.extra["provider"], "best")
        self.assertEqual(quote.call_target, "0x111111125421cA6dc452d289314280a0f8842A65")
        self.assertEqual(quote.approve_spender, "0x111111125421cA6dc452d289314280a0f8842A65")
        self.assertEqual(quote.calldata, "0xabcdef01")
        self.assertEqual(len(quote.extra["provider_results"]), 2)

    def test_aggregator_adapter_rejects_denied_euler_route_but_not_fluid(self):
        class FakeProvider:
            name = "okx"

            def __init__(self, protocols):
                self.protocols = protocols

            async def swap_exact_in(self, src, dst, amount_raw, taker, slippage_bps, disable_estimate):
                return SimpleNamespace(
                    src=src,
                    dst=dst,
                    amount_raw=amount_raw,
                    dst_amount_raw=1_001_000000,
                    router="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    calldata="0xabcdef01",
                    value=0,
                    approval_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    gas=123456,
                    protocols=self.protocols,
                    disable_rfq=False,
                    unsupported_reason="",
                )

        euler_protocols = [{"dexProtocol": {"dexName": "EulerSwap V1", "percent": "100"}}]
        adapter = _LiveAggregatorAdapter([FakeProvider(euler_protocols)], slippage_bps=0)
        quote = asyncio.run(adapter.quote_exact_in("WETH", "USDC", 10 ** 18, "0x0000000000000000000000000000000000000001"))
        self.assertFalse(quote.ok)
        self.assertIn("aggregator_route_contains_denied_dex", quote.disabled_reason)
        self.assertIn("dexName:EulerSwap V1", quote.extra["denied_dex_route_hits"])

        fluid_protocols = [{"dexProtocol": {"dexName": "Fluid", "percent": "100"}}]
        adapter = _LiveAggregatorAdapter([FakeProvider(fluid_protocols)], slippage_bps=0)
        quote = asyncio.run(adapter.quote_exact_in("WETH", "USDC", 10 ** 18, "0x0000000000000000000000000000000000000001"))
        self.assertTrue(quote.ok, quote.disabled_reason)

    def test_denied_dex_detector_uses_normalized_substring(self):
        protocols = [{"dexProtocol": {"dexName": "Euler Swap V2", "percent": "100"}}]
        denied, hits = _route_contains_denied_dex(protocols, patterns=("euler",))
        self.assertTrue(denied)
        self.assertIn("dexName:Euler Swap V2", hits)

    def test_native_first_weth_borrow_sells_native_then_agg_buys_weth(self):
        case = self

        class FakeFirmClient:
            async def get_firm_quote(self, token_in, token_out, amount_raw, taker):
                return SimpleNamespace(
                    amount_in_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    amount_out_raw=10_100 * 10 ** TOKENS["USDC"]["decimals"],
                    router="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
                    calldata="0x12345678abcdef",
                    value=0,
                    expiry=int(time.time()) + 24,
                    fetched_at=time.time(),
                )

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDC"

            def __init__(self):
                self._client = FakeFirmClient()

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual((token_in, token_out), ("WETH", "USDC"))
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=10_100 * 10 ** TOKENS["USDC"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    extra={"native_role": "WETH_SELL_OUTLET", "orderbook_age_ms": 1.0},
                )

        class FakeAggBuy(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual((token_in, token_out), ("USDC", "WETH"))
                case.assertEqual(amount_in_raw, 10_100 * 10 ** TOKENS["USDC"]["decimals"])
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=int(5.01 * 10 ** TOKENS["WETH"]["decimals"]),
                    source="live",
                    fetched_at=time.time(),
                    call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    calldata="0xabcdef01",
                    extra={"provider": "okx", "slippage_bps": 5},
                )

        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "weth_buy_agg": FakeAggBuy()},
            valuation=Valuation(eth_price_usdc=2000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0, eth_price_usdc=2000.0),
            size_grid_usdc=[5],
            taker="0x0000000000000000000000000000000000000001",
            bribe_share=0.0,
            anchored_margin_usdc=5.0,
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector.scan(families=("NW",)))[0]

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.shape_id, "NW.WETH.NATIVE_SELL_WETH.AGG_BUY_WETH_USDC")
        self.assertEqual(cand.flash_token, "WETH")
        self.assertEqual(cand.working_capital_raw, 5 * 10 ** TOKENS["WETH"]["decimals"])
        self.assertEqual(cand.route_summary(), "WETH--Native-->USDC--DexAggregator-->WETH")
        self.assertEqual(cand.profit_basket_raw["WETH"], int(0.01 * 10 ** TOKENS["WETH"]["decimals"]))
        self.assertAlmostEqual(cand.net_profit_usdc, 20.0)
        self.assertTrue(cand.legs[0].extra["firm_quote_locked"])

    def test_native_first_usdc_borrow_buys_native_then_agg_sells_weth(self):
        case = self

        class FakeFirmClient:
            async def get_firm_quote(self, token_in, token_out, amount_raw, taker):
                return SimpleNamespace(
                    amount_in_raw=10_000 * 10 ** TOKENS["USDC"]["decimals"],
                    amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    router="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
                    calldata="0x12345678abcdef",
                    value=0,
                    expiry=int(time.time()) + 24,
                    fetched_at=time.time(),
                )

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDC"

            def __init__(self):
                self._client = FakeFirmClient()

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual((token_in, token_out), ("USDC", "WETH"))
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    extra={"native_role": "WETH_BUY_SOURCE", "orderbook_age_ms": 1.0},
                )

        class FakeAggSell(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual((token_in, token_out), ("WETH", "USDC"))
                case.assertEqual(amount_in_raw, 5 * 10 ** TOKENS["WETH"]["decimals"])
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=10_020 * 10 ** TOKENS["USDC"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    calldata="0xabcdef01",
                    extra={"provider": "okx", "slippage_bps": 5},
                )

        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "weth_sell_agg": FakeAggSell()},
            valuation=Valuation(eth_price_usdc=2000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0, eth_price_usdc=2000.0),
            size_grid_usdc=[10_000],
            taker="0x0000000000000000000000000000000000000001",
            bribe_share=0.0,
            anchored_margin_usdc=5.0,
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector.scan(families=("NU",)))[0]

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.shape_id, "NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC")
        self.assertEqual(cand.flash_token, "USDC")
        self.assertEqual(cand.working_capital_raw, 10_000 * 10 ** TOKENS["USDC"]["decimals"])
        self.assertEqual(cand.route_summary(), "USDC--Native-->WETH--DexAggregator-->USDC")
        self.assertEqual(cand.profit_basket_raw["USDC"], 20 * 10 ** TOKENS["USDC"]["decimals"])
        self.assertAlmostEqual(cand.net_profit_usdc, 20.0)
        self.assertTrue(cand.legs[0].extra["firm_quote_locked"])

    def test_native_first_rejects_okx_floor_under_repayment(self):
        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDC"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=10_000 * 10 ** TOKENS["USDC"]["decimals"],
                    extra={"native_role": "WETH_SELL_OUTLET"},
                )

        class UnderfillAgg(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=int(4.99 * 10 ** TOKENS["WETH"]["decimals"]),
                    call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    calldata="0xabcdef01",
                )

        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "weth_buy_agg": UnderfillAgg()},
            valuation=Valuation(eth_price_usdc=2000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0, eth_price_usdc=2000.0),
            size_grid_usdc=[5],
            bribe_share=0.0,
            anchored_margin_usdc=0.0,
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector.scan(families=("NW",)))[0]

        self.assertTrue(cand.rejected)
        self.assertTrue(cand.reject_reason.startswith("unprofitable") or cand.reject_reason.startswith("native_first_weth_repay_underfill"))

    def test_native_anchored_family_locks_native_before_aggregator_acquisition(self):
        case = self

        class FakeFirmClient:
            async def get_firm_quote(self, token_in, token_out, amount_raw, taker):
                return SimpleNamespace(
                    amount_in_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    amount_out_raw=10_000 * 10 ** TOKENS["USDT"]["decimals"],
                    router="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
                    calldata="0x12345678abcdef",
                    value=0,
                    expiry=int(time.time()) + 24,
                    fetched_at=time.time(),
                )

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            def __init__(self):
                self._client = FakeFirmClient()

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual(token_in, "WETH")
                case.assertEqual(token_out, "USDT")
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=10_000 * 10 ** TOKENS["USDT"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    extra={"native_role": "WETH_SELL_OUTLET", "orderbook_age_ms": 1.0},
                )

        class FakeAgg(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                self.amount_in_raw = amount_in_raw
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    calldata="0xabcdef01",
                    extra={"provider": "okx"},
                )

        agg = FakeAgg()
        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "weth_buy_agg": agg},
            valuation=Valuation(eth_price_usdc=2000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0, eth_price_usdc=2000.0),
            size_grid_usdc=[5],
            taker="0x0000000000000000000000000000000000000001",
            bribe_share=0.5,
            anchored_margin_usdc=5.0,
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector.scan(families=("AN",)))[0]

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.shape_id, "AN.USDT.NATIVE_LOCK_SELL_WETH.AGG_BUY_WETH")
        self.assertEqual(cand.route_summary(), "USDT--DexAggregator-->WETH--Native-->USDT")
        self.assertEqual(agg.amount_in_raw, 9_990 * 10 ** TOKENS["USDT"]["decimals"])
        self.assertAlmostEqual(cand.gross_edge_usdc, 10.0)
        self.assertAlmostEqual(cand.bribe_usdc, 5.0)
        self.assertAlmostEqual(cand.net_profit_usdc, 5.0)
        self.assertEqual(cand.margin_usdc, 5.0)
        self.assertTrue(cand.legs[1].extra["firm_quote_locked"])
        self.assertEqual(cand.legs[1].call_target, "0xa5409ec958C83C3f309868babACA7c86DCB077c1")
        self.assertEqual(cand.legs[1].calldata, "0x12345678abcdef")

    def test_reverse_weth_borrow_family_sells_weth_then_buys_back_on_native(self):
        case = self

        class FakeFirmClient:
            async def get_firm_quote(self, token_in, token_out, amount_raw, taker):
                return SimpleNamespace(
                    amount_in_raw=9_990 * 10 ** TOKENS["USDT"]["decimals"],
                    amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    router="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
                    calldata="0x12345678abcdef",
                    value=0,
                    expiry=int(time.time()) + 24,
                    fetched_at=time.time(),
                )

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            def __init__(self):
                self._client = FakeFirmClient()

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual(token_in, "USDT")
                case.assertEqual(token_out, "WETH")
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    extra={"native_role": "WETH_BUY_SOURCE", "orderbook_age_ms": 1.0},
                )

        class FakeAggSell(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual(token_in, "WETH")
                case.assertEqual(token_out, "USDT")
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=10_000 * 10 ** TOKENS["USDT"]["decimals"],
                    source="live",
                    fetched_at=time.time(),
                    call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    calldata="0xabcdef01",
                    extra={"provider": "okx"},
                )

        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "weth_sell_agg": FakeAggSell()},
            valuation=Valuation(eth_price_usdc=2000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0, eth_price_usdc=2000.0),
            size_grid_usdc=[5],
            taker="0x0000000000000000000000000000000000000001",
            bribe_share=0.5,
            anchored_margin_usdc=5.0,
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector.scan(families=("AR",)))[0]

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.shape_id, "AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_USDT")
        self.assertEqual(cand.flash_token, "WETH")
        self.assertEqual(cand.working_capital_raw, 5 * 10 ** TOKENS["WETH"]["decimals"])
        self.assertEqual(cand.route_summary(), "WETH--DexAggregator-->USDT--Native-->WETH")
        self.assertEqual(cand.profit_basket_raw["USDT"], 10 * 10 ** TOKENS["USDT"]["decimals"])
        self.assertAlmostEqual(cand.gross_edge_usdc, 10.0)
        self.assertAlmostEqual(cand.bribe_usdc, 5.0)
        self.assertAlmostEqual(cand.net_profit_usdc, 5.0)
        self.assertEqual(cand.native_leg_role, "WETH_BUY_SOURCE")
        self.assertTrue(cand.legs[1].extra["firm_quote_locked"])

    def test_aggregator_adapter_rejects_routes_that_contain_native(self):
        class NativeRouteProvider:
            name = "native-inside"

            async def swap_exact_in(self, src, dst, amount_raw, taker, slippage_bps, disable_estimate):
                return SimpleNamespace(
                    provider=self.name,
                    src=src,
                    dst=dst,
                    amount_raw=amount_raw,
                    dst_amount_raw=1_000 * 10 ** TOKENS["DAI"]["decimals"],
                    router="0x111111125421cA6dc452d289314280a0f8842A65",
                    calldata="0xabcdef01",
                    value=0,
                    approval_spender="0x111111125421cA6dc452d289314280a0f8842A65",
                    gas=123456,
                    protocols=[{"name": "NativePmmAdapterV3"}],
                    unsupported_reason="",
                )

        adapter = _LiveAggregatorAdapter([NativeRouteProvider()], slippage_bps=20)
        quote = asyncio.run(adapter.quote_exact_in("USDT", "DAI", 1_000_000000, "0x0000000000000000000000000000000000000001"))

        self.assertFalse(quote.ok)
        self.assertIn("aggregator_route_contains_native", quote.disabled_reason)

    def test_univ3_live_adapter_selects_best_fee_tier(self):
        class FakeUniV3(_LiveUniV3Adapter):
            def __init__(self):
                super().__init__(side="buy", rpc_url="mock://rpc", fee_tiers=[500, 3000, 10000])

            def _quote_fee(self, token_in, token_out, amount_in_raw, fee):
                quotes = {500: 990, 3000: 1_010, 10000: 995}
                return quotes[fee], 123456 + fee, 7, 110000 + fee

        quote = asyncio.run(FakeUniV3().quote_exact_in("DAI", "WETH", 1_000, None))

        self.assertTrue(quote.ok, quote.disabled_reason)
        self.assertEqual(quote.amount_out_raw, 1_010)
        self.assertEqual(quote.extra["fee"], 3000)
        self.assertEqual(quote.extra["gas_estimate"], 113000)
        self.assertEqual(quote.call_target, "0xE592427A0AEce92De3Edee1F18E0157C05861564")

    def test_psm_live_adapter_labels_zero_fee_assumption_without_rpc(self):
        quote = asyncio.run(_LivePsmAdapter().quote_exact_in("USDC", "DAI", 1_000_000, None))

        self.assertTrue(quote.ok, quote.disabled_reason)
        self.assertEqual(quote.amount_out_raw, 10 ** 18)
        self.assertEqual(quote.extra["fee_source"], "assumed_zero(no_rpc)")
        self.assertEqual(quote.call_target, "0xf6e72Db5454dd049d0788e411b06CfAF16853042")

    def test_native_buy_weth_uses_budget_vwap(self):
        adapter = NativeQuoteAdapter(quote_symbol="USDT")
        adapter.enabled = True
        adapter._client = SimpleNamespace(
            orderbook=SimpleNamespace(
                timestamp=time.time(),
                usdt_bid_levels=[
                    SimpleNamespace(size=100.0, price=0.0005),  # 100 USDT -> 0.05 WETH
                    SimpleNamespace(size=100.0, price=0.0004),  # next 50 USDT -> 0.02 WETH
                ],
                weth_bid_levels=[],
            )
        )

        quote = asyncio.run(adapter.quote_exact_in("USDT", "WETH", 150_000000, None))

        self.assertTrue(quote.ok, quote.disabled_reason)
        self.assertEqual(quote.amount_out_raw, int(0.07 * 10 ** TOKENS["WETH"]["decimals"]))
        self.assertAlmostEqual(quote.extra["used_budget"], 150.0)
        self.assertAlmostEqual(quote.extra["unused_budget"], 0.0)
        self.assertEqual(quote.extra["levels_consumed"], 2)
        self.assertEqual(quote.extra["native_role"], "WETH_BUY_SOURCE")

    def test_native_buy_weth_rejects_insufficient_budget_fill(self):
        adapter = NativeQuoteAdapter(quote_symbol="USDT")
        adapter.enabled = True
        adapter._client = SimpleNamespace(
            orderbook=SimpleNamespace(
                timestamp=time.time(),
                usdt_bid_levels=[SimpleNamespace(size=100.0, price=0.0005)],
                weth_bid_levels=[],
            )
        )

        quote = asyncio.run(adapter.quote_exact_in("USDT", "WETH", 150_000000, None))

        self.assertFalse(quote.ok)
        self.assertEqual(quote.disabled_reason, "native_no_liquidity")

    def test_route_without_native_is_rejected(self):
        detector = MultiLegDetector(
            adapters={},
            valuation=Valuation(eth_price_usdc=3000.0),
            gas_model=GasModel(gas_units=0),
        )
        leg = LegQuote(
            venue="UniV3",
            token_in="USDC",
            token_out="USDC",
            amount_in_raw=1_000_000000,
            amount_out_raw=1_010_000000,
        )
        cand = Candidate(
            family="G",
            variant="no-native",
            input_token="USDC",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[leg],
            working_capital_raw=1_000_000000,
            flash_token="USDC",
        )

        detector._finalize(cand, final_token="USDC", final_raw=1_010_000000)

        self.assertTrue(cand.rejected)
        self.assertEqual(cand.reject_reason, "native_leg_missing")

    def test_dust_native_leg_is_rejected(self):
        detector = MultiLegDetector(
            adapters={},
            valuation=Valuation(eth_price_usdc=3000.0),
            gas_model=GasModel(gas_units=0),
            min_native_notional_usdc=100.0,
            min_native_share_bps=0.0,
        )
        leg = LegQuote(
            venue="Native",
            token_in="WETH",
            token_out="USDC",
            amount_in_raw=int(0.01 * 10 ** TOKENS["WETH"]["decimals"]),
            amount_out_raw=30_000000,
        )
        cand = Candidate(
            family="G",
            variant="dust-native",
            input_token="USDC",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[leg],
            working_capital_raw=1_000_000000,
            flash_token="USDC",
        )

        detector._finalize(cand, final_token="USDC", final_raw=1_010_000000)

        self.assertTrue(cand.rejected)
        self.assertTrue(cand.reject_reason.startswith("native_notional_too_small"))

    def test_meaningful_native_leg_can_pass_constraints(self):
        detector = MultiLegDetector(
            adapters={},
            valuation=Valuation(eth_price_usdc=3000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=100.0,
            min_native_share_bps=5_000.0,
        )
        leg = LegQuote(
            venue="Native",
            token_in="USDC",
            token_out="WETH",
            amount_in_raw=1_000_000000,
            amount_out_raw=1 * 10 ** TOKENS["WETH"]["decimals"],
            extra={"native_role": "WETH_BUY_SOURCE"},
        )
        cand = Candidate(
            family="G",
            variant="meaningful-native",
            input_token="USDC",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[leg],
            working_capital_raw=1_000_000000,
            flash_token="USDC",
        )

        detector._finalize(cand, final_token="WETH", final_raw=leg.amount_out_raw)

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.native_leg_role, "WETH_BUY_SOURCE")
        self.assertGreaterEqual(cand.native_notional_usdc, 3000.0)

    def test_template_b_keeps_native_quote_token_as_flash_token(self):
        case = self

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual(token_in, "USDT")
                case.assertEqual(token_out, "WETH")
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1 * 10 ** TOKENS["WETH"]["decimals"],
                    extra={"native_role": "WETH_BUY_SOURCE"},
                )

        class FakeUniSell(QuoteAdapter):
            name = "UniV3"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                case.assertEqual(token_in, "WETH")
                case.assertEqual(token_out, "USDT")
                return LegQuote(
                    venue="UniV3",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_010_000000,
                    extra={"fee": 500},
                )

        detector = MultiLegDetector(
            adapters={"native": FakeNative(), "univ3_sell": FakeUniSell()},
            valuation=Valuation(eth_price_usdc=3000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        cand = asyncio.run(detector._template_b(1000.0))

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.flash_token, "USDT")
        self.assertEqual(cand.input_token, "USDT")
        self.assertEqual(cand.legs[-1].token_out, "USDT")
        self.assertTrue(cand.executable)

    def test_template_a_can_chain_aggregator_psm_dai_univ3_native(self):
        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                self_last = (token_in, token_out)
                if self_last != ("WETH", "USDT"):
                    return self._disabled(token_in, token_out, amount_in_raw, "unexpected_native_pair")
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_020_000000,
                    extra={"native_role": "WETH_SELL_OUTLET"},
                )

        class FakeAgg(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_000_000000,
                    call_target="0x111111125421cA6dc452d289314280a0f8842A65",
                    approve_spender="0x111111125421cA6dc452d289314280a0f8842A65",
                    calldata="0xabcdef01",
                    extra={"provider": "fake"},
                )

        class FakeUniBuy(QuoteAdapter):
            name = "UniV3"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="UniV3",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1 * 10 ** TOKENS["WETH"]["decimals"],
                    extra={"fee": 500},
                )

        detector = MultiLegDetector(
            adapters={
                "native": FakeNative(),
                "stable_agg": FakeAgg(),
                "weth_buy_agg": FakeAgg(),
                "psm": _LivePsmAdapter(),
                "univ3_buy": FakeUniBuy(),
            },
            valuation=Valuation(eth_price_usdc=1000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
        )

        candidates = asyncio.run(detector._template_a_candidates(1000.0))
        cand = [
            c for c in candidates
            if c.variant == "USDT->DexAggregator->USDC->LitePSM->DAI->UniV3->WETH->Native->USDT"
        ][0]

        self.assertFalse(cand.rejected, cand.reject_reason)
        self.assertEqual(cand.flash_token, "USDT")
        self.assertEqual([leg.venue for leg in cand.legs], ["DexAggregator", "LitePSM", "UniV3", "Native"])
        self.assertEqual([leg.token_out for leg in cand.legs], ["USDC", "DAI", "WETH", "USDT"])
        self.assertTrue(cand.executable)

    def test_template_a_generates_stable_to_dai_strict_variants(self):
        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                if token_in != "WETH" or token_out not in ("USDT", "USDC"):
                    return self._disabled(token_in, token_out, amount_in_raw, "unexpected_native_pair")
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_020 * 10 ** TOKENS[token_out]["decimals"],
                    extra={"native_role": "WETH_SELL_OUTLET"},
                )

        class FakeAgg(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                human_in = amount_in_raw / 10 ** TOKENS[token_in]["decimals"]
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=int(human_in * 10 ** TOKENS[token_out]["decimals"]),
                    call_target="0x111111125421cA6dc452d289314280a0f8842A65",
                    approve_spender="0x111111125421cA6dc452d289314280a0f8842A65",
                    calldata="0xabcdef01",
                    extra={"provider": "fake"},
                )

        class FakeUniBuy(QuoteAdapter):
            name = "UniV3"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="UniV3",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1 * 10 ** TOKENS["WETH"]["decimals"],
                    extra={"fee": 500},
                )

        detector = MultiLegDetector(
            adapters={
                "native": FakeNative(),
                "stable_agg": FakeAgg(),
                "weth_buy_agg": FakeAgg(),
                "psm": _LivePsmAdapter(),
                "univ3_buy": FakeUniBuy(),
            },
            valuation=Valuation(eth_price_usdc=1000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
            family_a_input_tokens=("USDT", "USDC"),
        )

        candidates = asyncio.run(detector._template_a_candidates(1000.0))
        by_variant = {c.variant: c for c in candidates}

        expected = {
            "USDT->DexAggregator->WETH->Native->USDT": ["DexAggregator", "Native"],
            "USDT->DexAggregator->USDC->LitePSM->DAI->UniV3->WETH->Native->USDT": ["DexAggregator", "LitePSM", "UniV3", "Native"],
            "USDT->DexAggregator->USDC->LitePSM->DAI->DexAggregator->WETH->Native->USDT": ["DexAggregator", "LitePSM", "DexAggregator", "Native"],
            "USDT->DexAggregator->DAI->UniV3->WETH->Native->USDT": ["DexAggregator", "UniV3", "Native"],
            "USDT->DexAggregator->DAI->DexAggregator->WETH->Native->USDT": ["DexAggregator", "DexAggregator", "Native"],
            "USDC->DexAggregator->WETH->Native->USDC": ["DexAggregator", "Native"],
            "USDC->LitePSM->DAI->UniV3->WETH->Native->USDC": ["LitePSM", "UniV3", "Native"],
            "USDC->LitePSM->DAI->DexAggregator->WETH->Native->USDC": ["LitePSM", "DexAggregator", "Native"],
            "USDC->DexAggregator->DAI->UniV3->WETH->Native->USDC": ["DexAggregator", "UniV3", "Native"],
            "USDC->DexAggregator->DAI->DexAggregator->WETH->Native->USDC": ["DexAggregator", "DexAggregator", "Native"],
        }

        self.assertEqual(set(by_variant), set(expected))
        for variant, venues in expected.items():
            cand = by_variant[variant]
            self.assertFalse(cand.rejected, f"{variant}: {cand.reject_reason}")
            self.assertEqual([leg.venue for leg in cand.legs], venues)
            self.assertEqual(cand.legs[-1].venue, "Native")
            self.assertEqual(cand.legs[-1].token_out, cand.input_token)
            self.assertTrue(cand.executable)

        two_agg = by_variant["USDT->DexAggregator->USDC->LitePSM->DAI->DexAggregator->WETH->Native->USDT"]
        self.assertEqual(two_agg.shape_id, "A.USDT.AGG_USDC_PSM_DAI.AGG_WETH.NATIVE_USDT")
        self.assertEqual(two_agg.stable_to_dai_shape, "AGG_USDC_PSM_DAI")
        self.assertEqual(two_agg.dai_to_weth_shape, "AGG_WETH")
        self.assertEqual(two_agg.native_outlet_shape, "NATIVE_USDT")
        self.assertEqual(two_agg.aggregator_count, 2)
        self.assertEqual(two_agg.estimated_quote_calls, 3)
        self.assertTrue(two_agg.uses_psm)
        self.assertFalse(two_agg.uses_univ3_buy)
        self.assertTrue(two_agg.uses_aggregator_buy)
        row = _candidate_row(two_agg)
        self.assertEqual(row["shape_id"], two_agg.shape_id)
        self.assertEqual(row["aggregator_count"], 2)

        direct = by_variant["USDT->DexAggregator->WETH->Native->USDT"]
        self.assertEqual(direct.shape_id, "A.USDT.AGG_WETH.NATIVE_USDT")
        self.assertEqual(direct.stable_to_dai_shape, "SKIP_DAI")
        self.assertEqual(direct.dai_to_weth_shape, "AGG_WETH")
        self.assertEqual(direct.aggregator_count, 1)
        self.assertEqual(direct.estimated_quote_calls, 2)
        self.assertFalse(direct.uses_psm)
        self.assertTrue(direct.uses_aggregator_buy)

    def test_hot_policy_prunes_to_selected_shape_before_extra_quotes(self):
        calls = []

        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDT"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_020_000000,
                    extra={"native_role": "WETH_SELL_OUTLET"},
                )

        class CountingAgg(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                calls.append((token_in, token_out))
                if (token_in, token_out) != ("USDT", "USDC"):
                    raise AssertionError(f"unexpected aggregator quote: {token_in}->{token_out}")
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_000_000000,
                    call_target="0x111111125421cA6dc452d289314280a0f8842A65",
                    approve_spender="0x111111125421cA6dc452d289314280a0f8842A65",
                    calldata="0xabcdef01",
                )

        class FakeUniBuy(QuoteAdapter):
            name = "UniV3"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="UniV3",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1 * 10 ** TOKENS["WETH"]["decimals"],
                    extra={"fee": 500},
                )

        detector = MultiLegDetector(
            adapters={
                "native": FakeNative(),
                "stable_agg": CountingAgg(),
                "weth_buy_agg": CountingAgg(),
                "psm": _LivePsmAdapter(),
                "univ3_buy": FakeUniBuy(),
            },
            valuation=Valuation(eth_price_usdc=1000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
            family_a_input_tokens=("USDT",),
            route_policy="hot",
            hot_shapes=("A.USDT.AGG_USDC_PSM_DAI.UNIV3_WETH.NATIVE_USDT",),
        )

        candidates = asyncio.run(detector._template_a_candidates(1000.0))

        self.assertEqual(calls, [("USDT", "USDC")])
        self.assertEqual(len(candidates), 1)
        self.assertFalse(candidates[0].rejected, candidates[0].reject_reason)
        self.assertEqual(candidates[0].shape_id, "A.USDT.AGG_USDC_PSM_DAI.UNIV3_WETH.NATIVE_USDT")
        self.assertEqual(candidates[0].aggregator_count, 1)
        self.assertEqual(candidates[0].estimated_quote_calls, 3)

    def test_shape_summary_reports_best_shape_and_fork_hint(self):
        best = Candidate(
            family="A",
            variant="best",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[],
            working_capital_raw=1_000_000000,
            flash_token="USDT",
            shape_id="A.USDT.AGG_DAI.UNIV3_WETH.NATIVE_USDT",
            stable_to_dai_shape="AGG_DAI",
            dai_to_weth_shape="UNIV3_WETH",
            native_outlet_shape="NATIVE_USDT",
            net_profit_usdc=3.2,
            executable=True,
        )
        worse = Candidate(
            family="A",
            variant="worse",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[],
            working_capital_raw=1_000_000000,
            flash_token="USDT",
            shape_id="A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT",
            net_profit_usdc=-1.0,
            rejected=True,
            reject_reason="unprofitable",
        )
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            write_shape_summary([worse, best], path, "diagnostics/example.jsonl")
            with open(path) as f:
                data = json.loads(f.read())
        finally:
            if os.path.exists(path):
                os.unlink(path)

        self.assertEqual(data["best_shape_id"], best.shape_id)
        self.assertEqual(data["best_candidate_index"], 1)
        self.assertIn("--candidate-index 1", data["best_fork_replay_hint"])

    def test_write_diagnostics_auto_keeps_full_calldata_for_positive_net(self):
        leg = LegQuote(
            venue="DexAggregator",
            token_in="WETH",
            token_out="USDC",
            amount_in_raw=10 ** 18,
            amount_out_raw=2_000_000000,
            source="live",
            call_target="0x1111111111111111111111111111111111111111",
            approve_spender="0x2222222222222222222222222222222222222222",
            calldata="0x" + "ab" * 512,
            extra={
                "provider": "okx",
                "protocols": [{"dexName": "Uniswap V3", "percent": "100"}],
                "tx": {"to": "0x3333333333333333333333333333333333333333", "data": "0x" + "cd" * 512},
            },
        )
        rejected = Candidate(
            family="NU",
            variant="negative",
            input_token="USDC",
            size_label="50,000",
            size_usdc=50_000.0,
            legs=[leg],
            working_capital_raw=50_000_000000,
            flash_token="USDC",
            shape_id="NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC",
            net_profit_usdc=-1.0,
            executable=True,
            rejected=True,
            reject_reason="below_margin",
        )
        positive_rejected = Candidate(
            family="NU",
            variant="positive-but-rejected",
            input_token="USDC",
            size_label="100,000",
            size_usdc=100_000.0,
            legs=[leg],
            working_capital_raw=100_000_000000,
            flash_token="USDC",
            shape_id="NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC",
            net_profit_usdc=3.0,
            executable=True,
            rejected=True,
            reject_reason="aggregator_route_contains_denied_dex:euler",
        )
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        try:
            write_diagnostics([rejected, positive_rejected], None, path, jsonl_mode="auto")
            with open(path) as f:
                rows = [json.loads(line) for line in f if line.strip()]
        finally:
            if os.path.exists(path):
                os.unlink(path)

        self.assertEqual(rows[0]["diagnostic_mode"], "compact_route_summary")
        self.assertTrue(rows[0]["calldata_stripped"])
        self.assertEqual(rows[0]["legs"][0]["calldata"], "<stripped>")
        self.assertEqual(rows[0]["legs"][0]["extra"]["tx"]["data"], "<stripped>")
        self.assertEqual(rows[0]["legs"][0]["extra"]["protocols"][0]["dexName"], "Uniswap V3")
        self.assertEqual(rows[1]["diagnostic_mode"], "full_executable_candidate")
        self.assertFalse(rows[1]["calldata_stripped"])
        self.assertTrue(rows[1]["rejected"])
        self.assertEqual(rows[1]["legs"][0]["calldata"], leg.calldata)

    def test_template_a_rejects_aggregator_buy_leg_that_contains_native(self):
        class FakeNative(QuoteAdapter):
            name = "Native"
            quote_symbol = "USDC"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="Native",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=1_010 * 10 ** TOKENS[token_out]["decimals"],
                    extra={"native_role": "WETH_SELL_OUTLET"},
                )

        class RejectingAggBuy(QuoteAdapter):
            name = "DexAggregator"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return LegQuote(
                    venue="DexAggregator",
                    token_in=token_in,
                    token_out=token_out,
                    amount_in_raw=amount_in_raw,
                    amount_out_raw=0,
                    disabled_reason="aggregator_route_contains_native:protocol:NativePmmAdapterV3",
                )

        class DisabledUni(QuoteAdapter):
            name = "UniV3"

            async def quote_exact_in(self, token_in, token_out, amount_in_raw, taker):
                return self._disabled(token_in, token_out, amount_in_raw, "univ3_disabled_for_test")

        detector = MultiLegDetector(
            adapters={
                "native": FakeNative(),
                "psm": _LivePsmAdapter(),
                "univ3_buy": DisabledUni(),
                "weth_buy_agg": RejectingAggBuy(),
            },
            valuation=Valuation(eth_price_usdc=1000.0),
            gas_model=GasModel(gas_units=0, base_fee_gwei=0, priority_fee_gwei=0),
            min_native_notional_usdc=0.0,
            min_native_share_bps=0.0,
            family_a_input_tokens=("USDC",),
        )
        candidates = asyncio.run(detector._template_a_candidates(1000.0))
        agg_buy = [
            c for c in candidates
            if c.variant == "USDC->LitePSM->DAI->DexAggregator->WETH->Native->USDC"
        ][0]

        self.assertTrue(agg_buy.rejected)
        self.assertIn("aggregator_route_contains_native", agg_buy.reject_reason)


if __name__ == "__main__":
    unittest.main()
