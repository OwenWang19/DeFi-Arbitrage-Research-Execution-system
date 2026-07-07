import json
import os
import tempfile
import unittest

from optimizer.multileg_morpho_native_detector import Candidate, LegQuote, TOKENS

try:
    from executor.multileg_morpho_native_executor import (
        AggregatorBuilder,
        MultiLegExecutor,
        default_builders,
        load_candidate_jsonl,
    )
except SystemExit as exc:  # default system Python may not have eth_abi.
    AggregatorBuilder = None
    IMPORT_ERROR = str(exc)
else:
    IMPORT_ERROR = ""

try:
    from executor.multileg_morpho_native_fork_replay import is_replayable_family_a
except (Exception, SystemExit) as exc:
    is_replayable_family_a = None
    FORK_REPLAY_IMPORT_ERROR = str(exc)
else:
    FORK_REPLAY_IMPORT_ERROR = ""


@unittest.skipIf(AggregatorBuilder is None, IMPORT_ERROR)
class MultiLegMorphoNativeExecutorTest(unittest.TestCase):
    def test_aggregator_builder_uses_quote_calldata_and_separate_spender(self):
        leg = LegQuote(
            venue="DexAggregator",
            token_in="USDT",
            token_out="USDC",
            amount_in_raw=1_000_000000,
            amount_out_raw=999_900000,
            call_target="0x5E1f62Dac767b0491e3CE72469C217365D5B48cC",
            approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
            calldata="0x12345678abcdef",
            value_wei=0,
            extra={"provider": "okx"},
        )

        step = AggregatorBuilder().build(
            leg,
            contract_addr="0x0000000000000000000000000000000000000001",
            deadline=123,
        )

        self.assertEqual(step.target, "0x5E1f62Dac767b0491e3CE72469C217365D5B48cC")
        self.assertEqual(step.approve_spender, "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f")
        self.assertEqual(step.approve_amount, 1_000_000000)
        self.assertEqual(step.call_data.hex(), "12345678abcdef")

    def test_executor_consumes_locked_native_calldata_and_uses_margin_gate(self):
        agg_leg = LegQuote(
            venue="DexAggregator",
            token_in="USDT",
            token_out="WETH",
            amount_in_raw=9_990_000000,
            amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
            approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
            calldata="0xabcdef01",
            value_wei=0,
            extra={"provider": "okx"},
        )
        native_leg = LegQuote(
            venue="Native",
            token_in="WETH",
            token_out="USDT",
            amount_in_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            amount_out_raw=10_000_000000,
            call_target="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            approve_spender="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            calldata="0x12345678abcdef",
            value_wei=0,
            extra={"firm_quote_locked": True},
        )
        cand = Candidate(
            family="AN",
            variant="native-anchored",
            input_token="USDT",
            size_label="5 WETH",
            size_usdc=10_000.0,
            legs=[agg_leg, native_leg],
            working_capital_raw=9_990_000000,
            flash_token="USDT",
            gross_edge_usdc=10.0,
            gas_cost_usdc=0.0,
            bribe_usdc=5.0,
            margin_usdc=5.0,
            net_profit_usdc=5.0,
            executable=True,
        )
        executor = MultiLegExecutor(
            contract_addr="0x0000000000000000000000000000000000000001",
            builders=default_builders(native_mode="live", rfq_client=None),
            eth_price_usdc=2000.0,
            min_profit_usdc=1.0,
        )

        params = executor.build_params(cand, profit_receiver="0x0000000000000000000000000000000000000002")

        self.assertEqual(params.steps[1].target, "0xa5409ec958C83C3f309868babACA7c86DCB077c1")
        self.assertEqual(params.steps[1].call_data.hex(), "12345678abcdef")
        usdt_idx = params.check_tokens.index(TOKENS["USDT"]["address"])
        self.assertEqual(params.check_min_profit_delta[usdt_idx], 5_000000)
        self.assertGreater(params.builder_payment_wei, 0)

    def test_executor_reverse_weth_borrow_uses_weth_flash_and_stable_profit_gate(self):
        agg_leg = LegQuote(
            venue="DexAggregator",
            token_in="WETH",
            token_out="USDT",
            amount_in_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            amount_out_raw=10_000_000000,
            call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
            approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
            calldata="0xabcdef01",
            value_wei=0,
            extra={"provider": "okx"},
        )
        native_leg = LegQuote(
            venue="Native",
            token_in="USDT",
            token_out="WETH",
            amount_in_raw=9_990_000000,
            amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            call_target="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            approve_spender="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            calldata="0x12345678abcdef",
            value_wei=0,
            extra={"firm_quote_locked": True},
        )
        cand = Candidate(
            family="AR",
            variant="reverse",
            input_token="WETH",
            size_label="5 WETH",
            size_usdc=10_000.0,
            legs=[agg_leg, native_leg],
            working_capital_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            flash_token="WETH",
            gross_edge_usdc=10.0,
            gas_cost_usdc=0.0,
            bribe_usdc=5.0,
            margin_usdc=5.0,
            net_profit_usdc=5.0,
            profit_basket_raw={"USDT": 10_000000},
            profit_basket_usdc={"USDT": 10.0},
            executable=True,
        )
        executor = MultiLegExecutor(
            contract_addr="0x0000000000000000000000000000000000000001",
            builders=default_builders(native_mode="live", rfq_client=None),
            eth_price_usdc=2000.0,
            min_profit_usdc=1.0,
        )

        params = executor.build_params(cand, profit_receiver="0x0000000000000000000000000000000000000002")

        self.assertEqual(params.flash_token, TOKENS["WETH"]["address"])
        self.assertEqual(params.flash_amount, 5 * 10 ** TOKENS["WETH"]["decimals"])
        usdt_idx = params.check_tokens.index(TOKENS["USDT"]["address"])
        weth_idx = params.check_tokens.index(TOKENS["WETH"]["address"])
        self.assertEqual(params.check_min_profit_delta[usdt_idx], 5_000000)
        self.assertEqual(params.check_min_profit_delta[weth_idx], 0)
        self.assertEqual(params.steps[0].approve_token, TOKENS["WETH"]["address"])
        self.assertEqual(params.steps[1].approve_token, TOKENS["USDT"]["address"])

    def test_enforce_min_profit_delta_raises_primary_profit_gate(self):
        native_leg = LegQuote(
            venue="Native",
            token_in="USDC",
            token_out="WETH",
            amount_in_raw=100_000_000000,
            amount_out_raw=50 * 10 ** TOKENS["WETH"]["decimals"],
            call_target="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            approve_spender="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            calldata="0x12345678abcdef",
            value_wei=0,
            extra={"firm_quote_locked": True},
        )
        agg_leg = LegQuote(
            venue="DexAggregator",
            token_in="WETH",
            token_out="USDC",
            amount_in_raw=50 * 10 ** TOKENS["WETH"]["decimals"],
            amount_out_raw=100_050_000000,
            call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
            approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
            calldata="0xabcdef01",
            value_wei=0,
            extra={"provider": "okx"},
        )
        cand = Candidate(
            family="NU",
            variant="native-first",
            input_token="USDC",
            size_label="100000 USDC",
            size_usdc=100_000.0,
            legs=[native_leg, agg_leg],
            working_capital_raw=100_000_000000,
            flash_token="USDC",
            gross_edge_usdc=50.0,
            gas_cost_usdc=5.0,
            bribe_usdc=10.0,
            margin_usdc=0.5,
            net_profit_usdc=35.0,
            profit_basket_raw={"USDC": 50_000000},
            profit_basket_usdc={"USDC": 50.0},
            executable=True,
        )
        executor = MultiLegExecutor(
            contract_addr="0x0000000000000000000000000000000000000001",
            builders=default_builders(native_mode="live", rfq_client=None),
            eth_price_usdc=2000.0,
            min_profit_usdc=0.5,
        )
        params = executor.build_params(cand, profit_receiver="0x0000000000000000000000000000000000000002")
        usdc_idx = params.check_tokens.index(TOKENS["USDC"]["address"])
        self.assertEqual(params.check_min_profit_delta[usdc_idx], 500000)

        info = executor.enforce_min_profit_delta_usdc(params, cand, 32.25)

        self.assertEqual(info["profit_token"], "USDC")
        self.assertEqual(info["old_min_profit_delta_raw"], 500000)
        self.assertEqual(params.check_min_profit_delta[usdc_idx], 32_250000)

    def test_build_transaction_sets_eip1559_fields_and_total_value(self):
        agg_leg = LegQuote(
            venue="DexAggregator",
            token_in="USDT",
            token_out="WETH",
            amount_in_raw=9_990_000000,
            amount_out_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            call_target="0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
            approve_spender="0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
            calldata="0xabcdef01",
            value_wei=0,
            extra={"provider": "okx"},
        )
        native_leg = LegQuote(
            venue="Native",
            token_in="WETH",
            token_out="USDT",
            amount_in_raw=5 * 10 ** TOKENS["WETH"]["decimals"],
            amount_out_raw=10_000_000000,
            call_target="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            approve_spender="0xa5409ec958C83C3f309868babACA7c86DCB077c1",
            calldata="0x12345678abcdef",
            value_wei=123,
            extra={"firm_quote_locked": True},
        )
        cand = Candidate(
            family="AN",
            variant="native-anchored",
            input_token="USDT",
            size_label="5 WETH",
            size_usdc=10_000.0,
            legs=[agg_leg, native_leg],
            working_capital_raw=9_990_000000,
            flash_token="USDT",
            gross_edge_usdc=10.0,
            gas_cost_usdc=0.0,
            bribe_usdc=5.0,
            margin_usdc=5.0,
            net_profit_usdc=5.0,
            executable=True,
        )
        executor = MultiLegExecutor(
            contract_addr="0x0000000000000000000000000000000000000001",
            builders=default_builders(native_mode="live", rfq_client=None),
            eth_price_usdc=2000.0,
            min_profit_usdc=1.0,
        )
        params = executor.build_params(cand, profit_receiver="0x0000000000000000000000000000000000000002")

        tx = executor.build_transaction(
            params,
            from_addr="0x0000000000000000000000000000000000000003",
            nonce=7,
            gas_limit=2_500_000,
            gas_params={"maxFeePerGas": 10, "maxPriorityFeePerGas": 2},
            chain_id=1,
        )

        self.assertEqual(tx["type"], 2)
        self.assertEqual(tx["chainId"], 1)
        self.assertEqual(tx["to"], "0x0000000000000000000000000000000000000001")
        self.assertEqual(tx["from"], "0x0000000000000000000000000000000000000003")
        self.assertEqual(tx["nonce"], 7)
        self.assertEqual(tx["gas"], 2_500_000)
        self.assertEqual(tx["maxFeePerGas"], 10)
        self.assertEqual(tx["maxPriorityFeePerGas"], 2)
        self.assertTrue(tx["data"].startswith("0x"))
        self.assertEqual(tx["value"], params.total_value_wei())
        self.assertEqual(tx["value"], 123 + params.builder_payment_wei)

    def test_load_candidate_jsonl_preserves_executable_leg_metadata(self):
        row = {
            "family": "A",
            "variant": "diagnostic",
            "shape_id": "A.USDT.AGG_USDC_PSM_DAI.UNIV3_WETH.NATIVE_USDT",
            "stable_to_dai_shape": "AGG_USDC_PSM_DAI",
            "dai_to_weth_shape": "UNIV3_WETH",
            "native_outlet_shape": "NATIVE_USDT",
            "route_policy": "hot",
            "aggregator_count": 1,
            "estimated_quote_calls": 3,
            "uses_psm": True,
            "uses_univ3_buy": True,
            "uses_aggregator_buy": False,
            "size_usdc": 1000.0,
            "working_capital_raw": 1_000_000000,
            "flash_token": "USDT",
            "gross_edge_usdc": 2.0,
            "gas_cost_usdc": 1.0,
            "net_profit_usdc": 1.0,
            "executable": True,
            "rejected": False,
            "legs": [
                {
                    "venue": "DexAggregator",
                    "in": "USDT",
                    "out": "USDC",
                    "amount_in_raw": 1_000_000000,
                    "amount_out_raw": 999_900000,
                    "source": "live",
                    "call_target": "0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183",
                    "approve_spender": "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f",
                    "value_wei": 0,
                    "calldata": "0x12345678abcdef",
                    "extra": {"provider": "okx"},
                }
            ],
        }
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(row) + "\n")
            cand = load_candidate_jsonl(path, 0)
        finally:
            if os.path.exists(path):
                os.unlink(path)

        self.assertEqual(cand.route_summary(), "USDT--DexAggregator-->USDC")
        self.assertEqual(cand.working_capital_raw, 1_000_000000)
        self.assertEqual(cand.legs[0].call_target, "0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183")
        self.assertEqual(cand.legs[0].approve_spender, "0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f")
        self.assertEqual(cand.legs[0].calldata, "0x12345678abcdef")
        self.assertEqual(cand.shape_id, "A.USDT.AGG_USDC_PSM_DAI.UNIV3_WETH.NATIVE_USDT")
        self.assertEqual(cand.stable_to_dai_shape, "AGG_USDC_PSM_DAI")
        self.assertEqual(cand.dai_to_weth_shape, "UNIV3_WETH")
        self.assertEqual(cand.native_outlet_shape, "NATIVE_USDT")
        self.assertEqual(cand.route_policy, "hot")
        self.assertEqual(cand.aggregator_count, 1)
        self.assertEqual(cand.estimated_quote_calls, 3)
        self.assertTrue(cand.uses_psm)
        self.assertTrue(cand.uses_univ3_buy)
        self.assertFalse(cand.uses_aggregator_buy)

    @unittest.skipIf(is_replayable_family_a is None, FORK_REPLAY_IMPORT_ERROR)
    def test_fork_replay_filter_accepts_strict_family_a_shapes(self):
        def leg(venue, token_in, token_out):
            return LegQuote(
                venue=venue,
                token_in=token_in,
                token_out=token_out,
                amount_in_raw=1_000,
                amount_out_raw=1_000,
                calldata="0x1234" if venue == "DexAggregator" else None,
                call_target="0x111111125421cA6dc452d289314280a0f8842A65" if venue == "DexAggregator" else None,
                approve_spender="0x111111125421cA6dc452d289314280a0f8842A65" if venue == "DexAggregator" else None,
                extra={"fee": 500} if venue == "UniV3" else {"native_role": "WETH_SELL_OUTLET"} if venue == "Native" else {},
            )

        direct = Candidate(
            family="A",
            variant="direct",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[
                leg("DexAggregator", "USDT", "DAI"),
                leg("UniV3", "DAI", "WETH"),
                leg("Native", "WETH", "USDT"),
            ],
            working_capital_raw=1_000 * 10 ** TOKENS["USDT"]["decimals"],
            flash_token="USDT",
            executable=True,
        )
        explicit_psm = Candidate(
            family="A",
            variant="psm",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[
                leg("DexAggregator", "USDT", "USDC"),
                leg("LitePSM", "USDC", "DAI"),
                leg("UniV3", "DAI", "WETH"),
                leg("Native", "WETH", "USDT"),
            ],
            working_capital_raw=1_000 * 10 ** TOKENS["USDT"]["decimals"],
            flash_token="USDT",
            executable=True,
        )
        aggregator_buy = Candidate(
            family="A",
            variant="aggregator-buy",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[
                leg("DexAggregator", "USDT", "DAI"),
                leg("DexAggregator", "DAI", "WETH"),
                leg("Native", "WETH", "USDT"),
            ],
            working_capital_raw=1_000 * 10 ** TOKENS["USDT"]["decimals"],
            flash_token="USDT",
            executable=True,
        )
        direct_weth = Candidate(
            family="A",
            variant="direct-weth",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[
                leg("DexAggregator", "USDT", "WETH"),
                leg("Native", "WETH", "USDT"),
            ],
            working_capital_raw=1_000 * 10 ** TOKENS["USDT"]["decimals"],
            flash_token="USDT",
            shape_id="A.USDT.AGG_WETH.NATIVE_USDT",
            executable=True,
        )
        no_native = Candidate(
            family="A",
            variant="bad",
            input_token="USDT",
            size_label="1,000",
            size_usdc=1000.0,
            legs=[
                leg("DexAggregator", "USDT", "DAI"),
                leg("UniV3", "DAI", "WETH"),
            ],
            working_capital_raw=1_000 * 10 ** TOKENS["USDT"]["decimals"],
            flash_token="USDT",
            executable=True,
        )

        self.assertTrue(is_replayable_family_a(direct))
        self.assertTrue(is_replayable_family_a(explicit_psm))
        self.assertTrue(is_replayable_family_a(aggregator_buy))
        self.assertTrue(is_replayable_family_a(direct_weth))
        self.assertFalse(is_replayable_family_a(no_native))


if __name__ == "__main__":
    unittest.main()
