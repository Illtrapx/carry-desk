import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from carrydesk.engine import Perp, parse_fees
from carrydesk.server import Dashboard, handler_for


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.loads = 0
        self.db = Path(temp.name) / "history.db"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(
            Dashboard(self.load, history_path=self.db, snapshots=None)
        ))
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def load(self):
        # Synthetic test-only quotes. The APR and the small capacity each trigger a flag.
        self.loads += 1
        markets = [
            Perp("X", 1, "binance", "USDT", 0.0, 500_000, 20_000_000, 1.0, 8),
            Perp("X", 1, "bybit", "USDT", 0.006, 2_000_000, 20_000_000, 1.0, 8),
        ]
        fees = parse_fees({"exchanges": [{"exchange_slug": venue, "quotes": [{"taker_fees": 0.04}]}
                                        for venue in ("binance", "bybit")]})
        return markets, fees

    def request(self, path):
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{path}", timeout=3) as response:
            return response.read()

    def test_modes_share_market_refresh_and_keep_suspect_rows(self):
        self.assertIn(b"<title>Carry Desk</title>", self.request("/"))
        with patch("carrydesk.server.time.monotonic", return_value=100) as clock:
            carry = json.loads(self.request("/api/opps"))
            farm = json.loads(self.request("/api/opps?mode=farm&hold=6&fees=maker"))
            self.assertEqual(carry["updated_at"], farm["updated_at"])
            self.assertEqual(self.loads, 1)
            self.assertEqual(farm["hold_hours"], 6)
            self.assertEqual(farm["fees"], "maker")
            self.assertFalse(carry["opportunities"][0]["fee_assumed"])
            self.assertTrue(farm["opportunities"][0]["fee_assumed"])
            self.assertEqual(farm["opportunities"][0]["suspect_reasons"],
                             ["Gross APR above 500%", "Capacity below $10,000"])
            self.assertEqual(farm["opportunities"][0]["polls"], 1)
            clock.return_value = 160
            refreshed = json.loads(self.request("/api/opps"))
            self.assertEqual(self.loads, 2)
            self.assertEqual(refreshed["opportunities"][0]["polls"], 2)

    def test_invalid_settings_do_not_fetch_market_data(self):
        for query in ("mode=other", "fees=other", "hold=NaN", "hold=0"):
            with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                self.request("/api/opps?" + query)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        self.assertEqual(self.loads, 0)
