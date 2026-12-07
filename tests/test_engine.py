import json
import unittest
from pathlib import Path

from carrydesk import engine as E
from carrydesk.engine import Perp


def perp(ex, fr, coin="X", cid=1, oi=1e8, vol=1e9, hours=8):
    return Perp(coin, cid, ex, "USDT", fr, oi, vol, 100.0, hours)


def evidence(filename):
    directory = Path(__file__).resolve().parents[1] / "evidence"
    return json.loads((directory / filename).read_text())["data_sample"]


class EngineTests(unittest.TestCase):
    def test_interval_normalisation(self):
        # Rates for configured 8h and 1h periods both pay 0.0001 per hour.
        opps = list(E.pair_opps([perp("a", 0.0008), perp("b", 0.0001)],
                                {}, {"a": 8, "b": 1}, 72, 0.01, False))
        self.assertTrue(all(abs(o.spread_hr) < 1e-12 for o in opps))

    def test_cost_per_million_volume_is_fee_rate(self):
        fees = {"a": (0.0002, 0.0005), "b": (0.0002, 0.0005)}
        o = next(E.pair_opps([perp("a", 0.0001), perp("b", 0.0001)], fees, {}, 4, 0.01, False))
        self.assertAlmostEqual(o.cost_per_m_volume, 500.0)  # 5 bps of volume on $1M

    def test_long_low_funding_short_high_funding(self):
        fees = {"a": (0, 0.0005), "b": (0, 0.0005)}
        best = E.rank([perp("a", 0.0001), perp("b", 0.0005)], fees, hold_hours=72)[0]
        self.assertEqual((best.long_ex, best.short_ex), ("a", "b"))
        self.assertAlmostEqual(best.spread_hr, (0.0005 - 0.0001) / 8)
        self.assertGreater(best.net_over_hold, 0)

    def test_raw_intervals_and_default_exclusions(self):
        hourly = perp("hyperliquid", 0.0001, hours=1)
        four_hour = perp("binance", 0.0004, hours=4)
        unknown = perp("bybit", 0.0008, hours=None)
        self.assertFalse(hourly.interval_uncertain)
        self.assertTrue(four_hour.interval_uncertain)
        self.assertTrue(unknown.interval_uncertain)
        self.assertEqual(E.rank([hourly, four_hour, unknown], {}), [])
        result = E.rank([hourly, four_hour], {}, include_uncertain=True)[0]
        self.assertTrue(result.interval_uncertain)
        self.assertAlmostEqual(result.spread_hr, 0)

    def test_breakeven_hours(self):
        fees = {"a": (0, 0.0005), "b": (0, 0.0005)}
        o = E.rank([perp("a", 0.0), perp("b", 0.0008)], fees, hold_hours=10)[0]
        self.assertAlmostEqual(o.breakeven_h, 0.002 / (0.0008 / 8))  # 20h

    def test_negative_funding_pays_the_long(self):
        fees = {"a": (0, 0.0005), "b": (0, 0.0005)}
        best = E.rank([perp("a", -0.0003), perp("b", 0.0002)], fees)[0]
        self.assertEqual((best.long_ex, best.short_ex), ("a", "b"))

    def test_capacity_and_liquidity_filters(self):
        vs = [perp("a", 0.0001, oi=1e6), perp("b", 0.0009, oi=1e6)]
        self.assertEqual(E.rank(vs, {}, min_oi=2e6), [])
        self.assertEqual(E.rank(vs, {}, min_oi=1e5, min_capacity=1e5), [])
        self.assertEqual(len(E.rank(vs, {}, min_oi=1e5, min_vol=1e6)), 1)

    def test_missing_fee_is_flagged(self):
        o = E.rank([perp("a", 0.0), perp("b", 0.0008)], {})[0]
        self.assertTrue(o.fee_assumed)

    def test_parse_filters_and_dedupe(self):
        def mp(cat="perpetual", quote="USDT", outlier=False, oi=5e6, fr=0.0001):
            return {"category": cat, "outlier_detected": outlier, "exclusions": None,
                    "market_pair_base": {"symbol": "BTC", "crypto_id": 1},
                    "market_pair_quote": {"symbol": quote},
                    "exchange_reported_quotes": [{"funding_rate": fr}],
                    "quotes": [{"convert_symbol": "USD", "open_interest": oi,
                                "volume_24h": 1e7, "price": 100}]}
        data = {"exchange_slug": "binance", "market_pairs": [
            mp(), mp(quote="USDC", oi=9e6), mp(cat="futures"), mp(outlier=True), mp(quote="BTC"),
            mp(fr=None)]}
        parsed = E.parse_market_pairs(data)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(E.dedupe(parsed)[0].oi_usd, 9e6)

    def test_parse_fees_percent_to_fraction(self):
        data = evidence("20261207T101936180951Z_v5_exchange_derivatives_list.json")
        self.assertEqual(E.parse_fees(data)["binance"], (0.0002, 0.0004))

    def test_native_interval_applies_only_to_matching_contract(self):
        data = evidence("20261207T101958174059Z_v5_exchange_derivatives_market-pairs_list_latest.json")
        perps = E.parse_market_pairs(data, {"BTC": 8})
        btc = {p.quote: p for p in perps if p.coin == "BTC"}
        self.assertEqual(btc["USDT"].native_interval_h, 8)
        self.assertTrue(btc["USDC"].interval_uncertain)

    def test_parse_uses_usd_quote_when_eur_is_first(self):
        data = evidence("20261207T101958174059Z_v5_exchange_derivatives_market-pairs_list_latest.json")
        market = next(pair for pair in data["market_pairs"] if pair["market_pair_symbol"] == "BTC/USDT")
        usd, eur = market["quotes"]
        market["quotes"] = [eur, usd]
        parsed = E.parse_market_pairs({**data, "market_pairs": [market]})
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].oi_usd, usd["open_interest"])
        self.assertEqual(parsed[0].vol_usd, usd["volume_24h"])
        market["quotes"] = [eur]
        self.assertEqual(E.parse_market_pairs({**data, "market_pairs": [market]}), [])

if __name__ == "__main__":
    unittest.main()
