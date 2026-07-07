import unittest

from feeds.okx_client import _join_unique_csv, _match_liquidity_dex_ids


class OKXClientHelpersTest(unittest.TestCase):
    def test_match_liquidity_dex_ids_uses_normalized_euler_substring(self):
        sources = [
            {"id": "401", "name": "Fluid"},
            {"id": "777", "name": "EulerSwap V1"},
            {"id": "778", "name": "Euler Swap V2"},
            {"id": "438", "name": "Uniswap V4"},
        ]

        ids, names = _match_liquidity_dex_ids(sources, ["euler"])

        self.assertEqual(ids, ["777", "778"])
        self.assertEqual(names, ["EulerSwap V1", "Euler Swap V2"])

    def test_join_unique_csv_preserves_manual_ids_and_appends_discovered(self):
        self.assertEqual(_join_unique_csv("406,450", "777,406,778"), "406,450,777,778")


if __name__ == "__main__":
    unittest.main()
