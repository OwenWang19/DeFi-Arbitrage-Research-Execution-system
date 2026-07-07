from __future__ import annotations

import time
import unittest
from types import SimpleNamespace

from web3 import Web3

from executor.multileg_self_developed_router_executor import (
    DEFAULT_EXECUTOR_WALLET,
    MULTILEG_SELF_DEVELOPED_ROUTER_ABI,
    MultiLegSelfDevelopedRouterExecutor,
)
from feeds.native_rfq import FirmQuote
from optimizer.multileg_self_developed_router import (
    SelfDevelopedFirmQuotePoint,
    SelfDevelopedRouterLeg,
    SelfDevelopedRouterQuote,
)


class _FakeEth:
    def get_block(self, _tag):
        return {"baseFeePerGas": 1_000_000_000}


class _FakeW3:
    eth = _FakeEth()


def _firm_quote_and_point():
    now = time.time()
    router = "0xa540ec8C73322200d68E1B86c471A5C850854f22"
    fq = FirmQuote(
        token_in="USDC",
        token_out="WETH",
        amount_in_raw=100_000 * 10**6,
        amount_out_raw=60 * 10**18,
        amount_in_human=100_000.0,
        amount_out_human=60.0,
        router=router,
        calldata="0x12345678",
        value=0,
        expiry=int(now) + 60,
        fetched_at=now,
        raw={},
    )
    legs = [
        SelfDevelopedRouterLeg(
            venue="selfdev USDC/WETH 0.05%",
            route="direct_usdc",
            pool_address="0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640",
            fee=500,
            zero_for_one=True,
            weth_in_raw=40 * 10**18,
            usdc_out_raw=70_000 * 10**6,
        ),
        SelfDevelopedRouterLeg(
            venue="selfdev DAI/WETH 0.05% -> LitePSM",
            route="dai_psm",
            pool_address="0x60594a405d53811d3BC4766596EFD80fd545A270",
            fee=500,
            zero_for_one=False,
            weth_in_raw=20 * 10**18,
            usdc_out_raw=35_000 * 10**6,
            dai_out_raw=35_000 * 10**18,
        ),
    ]
    rq = SelfDevelopedRouterQuote(
        weth_in_raw=60 * 10**18,
        usdc_out_raw=105_000 * 10**6,
        legs=legs,
        psm_usdc_cap_start_raw=1_000_000 * 10**6,
        psm_usdc_cap_left_raw=965_000 * 10**6,
        chunk_size_weth=0.1,
    )
    point = SelfDevelopedFirmQuotePoint(
        requested_target_weth=60.0,
        amount_in_raw=fq.amount_in_raw,
        amount_out_raw=fq.amount_out_raw,
        amount_in_usdc=fq.amount_in_human,
        amount_out_weth=fq.amount_out_human,
        router_quote=rq,
        profit_usdc_no_gas=5_000.0,
        router=router,
        value_wei=0,
        expiry=fq.expiry,
        fetched_at=fq.fetched_at,
        calldata_selector="0x12345678",
        calldata_bytes=4,
    )
    return fq, point


class SelfDevelopedRouterExecutorTest(unittest.TestCase):
    def test_build_plan_uses_101_base_fee_priority_and_70pct_bribe(self):
        fq, point = _firm_quote_and_point()
        plan = MultiLegSelfDevelopedRouterExecutor.build_plan(
            w3=_FakeW3(),
            firm_quote=fq,
            firm_quote_point=point,
            eth_price_usdc=2000.0,
            gas_units_for_min_profit=1_000_000,
            bribe_share=0.70,
            min_live_profit_usdc=0.5,
        )

        self.assertEqual(plan.gas_price_wei, 2_010_000_000)
        self.assertAlmostEqual(plan.planned_gas_usdc, 4.02, places=9)
        self.assertGreater(plan.coinbase_bribe_wei, 0)
        self.assertGreater(plan.min_profit_delta_usdc, plan.planned_gas_usdc + 0.5)
        self.assertEqual(plan.profit_receiver, Web3.to_checksum_address(DEFAULT_EXECUTOR_WALLET))

    def test_execution_params_and_abi_encoding(self):
        fq, point = _firm_quote_and_point()
        plan = MultiLegSelfDevelopedRouterExecutor.build_plan(
            w3=_FakeW3(),
            firm_quote=fq,
            firm_quote_point=point,
            eth_price_usdc=2000.0,
            gas_units_for_min_profit=1_000_000,
            bribe_share=0.70,
            min_live_profit_usdc=0.5,
            psm_fee_buffer_bps=1,
        )
        params = MultiLegSelfDevelopedRouterExecutor.execution_params(plan)

        self.assertEqual(params[0], 100_000 * 10**6)
        self.assertEqual(len(params[5]), 2)
        self.assertEqual(params[5][0][4], 0)
        self.assertEqual(params[5][1][4], 1)
        self.assertEqual(params[6], 35_000 * 10**6)
        self.assertGreater(params[7], 35_000 * 10**18)
        self.assertEqual(params[8], 35_000 * 10**6)

        executor = MultiLegSelfDevelopedRouterExecutor.__new__(MultiLegSelfDevelopedRouterExecutor)
        executor._fb = SimpleNamespace(
            w3=Web3(),
            account=SimpleNamespace(address=Web3.to_checksum_address(DEFAULT_EXECUTOR_WALLET)),
        )
        executor._contract_addr = "0x1111111111111111111111111111111111111111"
        executor._contract = executor._fb.w3.eth.contract(
            address=executor._contract_addr,
            abi=MULTILEG_SELF_DEVELOPED_ROUTER_ABI,
        )
        calldata = executor.encode_calldata(plan)
        self.assertTrue(calldata.startswith("0x"))
        self.assertGreater(len(calldata), 10)


if __name__ == "__main__":
    unittest.main()
