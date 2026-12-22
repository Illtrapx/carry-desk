import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from carrydesk.cmc import CMCError
from carrydesk.engine import Perp, parse_fees
from carrydesk.server import Dashboard, handler_for
from carrydesk.store import History, Persistence


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.loads = 0
        self.db = Path(temp.name) / "history.db"
        self.dashboard = Dashboard(self.load, history_path=self.db)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.dashboard))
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
        page = self.request("/")
        self.assertIn(b"<title>Carry Desk</title>", page)
        self.assertIn(b"How to read this page", page)
        self.assertIn(b"Synthetic demo data", page)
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
            self.assertEqual(farm["opportunities"][0]["polls"], 0)
            self.assertFalse(self.db.exists())
            clock.return_value = 160
            refreshed = json.loads(self.request("/api/opps"))
            self.assertEqual(self.loads, 2)
            self.assertEqual(refreshed["opportunities"][0]["polls"], 0)

    def test_invalid_settings_do_not_fetch_market_data(self):
        for query in ("mode=other", "fees=other", "hold=NaN", "hold=0"):
            with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                self.request("/api/opps?" + query)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        self.assertEqual(self.loads, 0)

    def test_public_ttl_is_shared_across_queries_and_refreshes_at_expiry(self):
        self.dashboard.cache_ttl = 600
        with patch("carrydesk.server.time.monotonic", return_value=100) as clock:
            original = json.loads(self.request("/api/opps"))
            clock.return_value = 699
            cached = json.loads(self.request("/api/opps?mode=farm&fees=maker"))
            self.assertEqual(original["updated_at"], cached["updated_at"])
            self.assertEqual(self.loads, 1)
            clock.return_value = 700
            self.request("/api/opps")
            self.assertEqual(self.loads, 2)

    def test_upstream_errors_are_redacted_and_use_same_retry_window(self):
        secret = "private-credential-and-config"
        self.dashboard.cache_ttl = 600
        with patch.object(self.dashboard, "load", side_effect=CMCError(secret)) as failed:
            for suffix in ("", "?mode=farm"):
                with self.assertRaises(HTTPError) as error:
                    self.request("/api/opps" + suffix)
                with error.exception as response:
                    self.assertEqual(response.code, 503)
                    self.assertNotIn(secret.encode(), response.read())
            failed.assert_called_once()

    def test_refresh_failure_keeps_the_last_snapshot_and_marks_it_stale(self):
        with patch("carrydesk.server.time.monotonic", return_value=100) as clock:
            original = json.loads(self.request("/api/opps"))
            self.assertFalse(original["stale"])
            self.dashboard.load = lambda: (_ for _ in ()).throw(CMCError("down"))
            clock.return_value = 160
            stale = json.loads(self.request("/api/opps?mode=farm"))
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["updated_at"], original["updated_at"])
            self.assertEqual(stale["opportunities"][0]["coin"], original["opportunities"][0]["coin"])

    def test_only_dashboard_and_opportunity_feed_are_public(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        for request, status in ((Request(base + "/api/opps", method="POST"), 405),
                                (Request(base + "/evidence/calls.log"), 404),
                                (Request(base + "/history.db"), 404)):
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=3)
            with error.exception as response:
                self.assertEqual(response.code, status)
        self.assertEqual(self.loads, 0)

    def test_ten_requests_leave_collector_history_and_streaks_unchanged(self):
        row = {"coin": "X", "long_ex": "binance", "short_ex": "bybit", "spread_hr": 0.00075,
               "net_over_hold": 0.05, "capacity_usd": 5_000}
        with History(self.db, snapshots=None) as history:
            for stamp in (1000.25, 1060.25, 1120.25, 1480.25, 1540.25):
                history.record(stamp, [row])
            before = history.persistence()
        self.assertEqual(before, {("X", "binance", "bybit"): Persistence(2, 1 / 60)})

        def counts():
            with History(self.db, read_only=True) as history:
                return tuple(history.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                             for table in ("snapshots", "opportunities"))

        before_counts = counts()
        with patch("carrydesk.server.time.monotonic", return_value=100) as clock:
            for request in range(10):
                clock.return_value = 100 + 60 * request
                query = "?mode=farm&fees=maker" if request % 2 else ""
                data = json.loads(self.request("/api/opps" + query))
                self.assertEqual(data["opportunities"][0]["polls"], 2)
                self.assertEqual(data["opportunities"][0]["stable_hours"], 1 / 60)
        self.assertEqual(self.loads, 10)
        self.assertEqual(counts(), before_counts)
        with History(self.db, read_only=True) as history:
            self.assertEqual(history.persistence(), before)

    def test_demo_mode_labels_synthetic_streaks_without_writing_history(self):
        from carrydesk.sample import build

        dashboard = Dashboard(build, demo=True, history_path=self.db)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(dashboard))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        with urlopen(f"http://127.0.0.1:{server.server_port}/api/opps", timeout=3) as response:
            data = json.loads(response.read())
        self.assertTrue(data["demo"])
        self.assertFalse(data["stale"])
        self.assertTrue(data["opportunities"])
        self.assertGreaterEqual(data["opportunities"][0]["polls"], 1)
        self.assertFalse(self.db.exists())
        venues = {row["long_ex"] for row in data["opportunities"]} | {row["short_ex"] for row in data["opportunities"]}
        self.assertTrue(venues <= {"binance", "bybit", "hyperliquid"})
