import unittest
from types import SimpleNamespace

from scripts.multileg_private_submit_once import (
    _classify_eth_call_revert,
    _effective_gas_price_wei,
    _gas_cost_usdc,
)


def _step_call_failed(index: int, inner: bytes) -> str:
    selector = bytes.fromhex("ad4a0872")
    index_word = int(index).to_bytes(32, "big")
    offset_word = int(64).to_bytes(32, "big")
    length_word = len(inner).to_bytes(32, "big")
    padding = b"\x00" * ((32 - len(inner) % 32) % 32)
    return "0x" + (selector + index_word + offset_word + length_word + inner + padding).hex()


def _error_string(message: str) -> bytes:
    selector = bytes.fromhex("08c379a0")
    encoded = message.encode()
    return (
        selector
        + int(32).to_bytes(32, "big")
        + len(encoded).to_bytes(32, "big")
        + encoded
        + b"\x00" * ((32 - len(encoded) % 32) % 32)
    )


class MultiLegPrivateSubmitRevertTest(unittest.TestCase):
    def test_gas_cost_uses_effective_base_plus_priority(self):
        gas_params = {
            "maxFeePerGas": 5_000_000_000,          # 2 * 2 gwei base + 1 gwei priority
            "maxPriorityFeePerGas": 1_000_000_000,
        }

        self.assertEqual(_effective_gas_price_wei(gas_params), 3_000_000_000)
        self.assertAlmostEqual(
            _gas_cost_usdc(
                gas_estimate=2_000_000,
                gas_params=gas_params,
                eth_price_usdc=1900.0,
                multiplier=1.0,
            ),
            11.4,
            places=6,
        )

    def test_classifies_euler_account_liquidity_as_execution_context(self):
        cand = SimpleNamespace(
            legs=[
                SimpleNamespace(venue="Native", token_in="USDC", token_out="WETH", extra={}),
                SimpleNamespace(
                    venue="DexAggregator",
                    token_in="WETH",
                    token_out="USDC",
                    extra={"protocols": [{"dexProtocol": {"dexName": "EulerSwap V1"}}]},
                ),
            ]
        )

        decoded = _classify_eth_call_revert(_step_call_failed(1, bytes.fromhex("34373fbc")), cand)

        self.assertEqual(decoded["category"], "execution_context_revert")
        self.assertEqual(decoded["error_name"], "E_AccountLiquidity()")
        self.assertEqual(decoded["step_index"], 1)
        self.assertEqual(decoded["step_venue"], "DexAggregator")
        self.assertEqual(decoded["dex_protocol_names"], ["EulerSwap V1"])

    def test_classifies_min_return_and_keeps_unknown_bucket(self):
        cand = SimpleNamespace(legs=[SimpleNamespace(venue="DexAggregator", token_in="WETH", token_out="USDC", extra={})])
        min_return = _classify_eth_call_revert(
            _step_call_failed(0, _error_string("Min return not reached")),
            cand,
        )
        self.assertEqual(min_return["category"], "economic_min_return_revert")
        self.assertEqual(min_return["message"], "Min return not reached")

        unknown = _classify_eth_call_revert(_step_call_failed(0, bytes.fromhex("deadbeef")), cand)
        self.assertEqual(unknown["category"], "unknown_revert")
        self.assertEqual(unknown["raw_selector"], "0xdeadbeef")


if __name__ == "__main__":
    unittest.main()
