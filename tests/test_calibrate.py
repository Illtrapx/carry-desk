import json
from pathlib import Path
import unittest

from carrydesk.calibrate import COINS, cmc_rates, verdict


def observations(normalized=False):
    rows = []
    for coin in COINS:
        for venue, hours in [("hyperliquid", 1), ("binance", 4 if coin == "HYPE" else 8), ("bybit", 8)]:
            rows.append((venue, hours, 8 / hours if normalized else 1))
    return rows


class CalibrationTests(unittest.TestCase):
    def test_match_live_contract_and_reject_duplicate(self):
        name = "20261207T104914420221Z_v5_cryptocurrency_derivatives_market-pairs_list_latest.json"
        data = json.loads((Path(__file__).resolve().parents[1] / "evidence" / name).read_text())["data_sample"]
        rates = cmc_rates(data, "HYPE")
        self.assertEqual(set(rates), {"binance", "hyperliquid"})
        self.assertAlmostEqual(rates["binance"][0], -0.00003085)
        self.assertEqual(cmc_rates(data, "BTC"), {})
        data["market_pairs"] *= 2
        self.assertEqual(cmc_rates(data, "HYPE"), {})

    def test_raw(self):
        self.assertTrue(verdict(observations()).startswith("Raw"))

    def test_normalized(self):
        self.assertTrue(verdict(observations(True)).startswith("Normalized"))

    def test_disagreeing_short_interval(self):
        rows = observations()
        rows[-2] = ("binance", 4, 2)
        self.assertTrue(verdict(rows).startswith("Inconclusive"))

    def test_missing_observation(self):
        self.assertTrue(verdict(observations()[:-1]).startswith("Inconclusive"))

    def test_no_short_centralized_contract(self):
        rows = [(v, 8 if v == "binance" else h, r) for v, h, r in observations()]
        self.assertTrue(verdict(rows).startswith("Inconclusive"))
