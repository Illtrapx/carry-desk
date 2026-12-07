import json
import tempfile
import unittest
from pathlib import Path

from carrydesk.store import History, Persistence


def row(coin="BTC", long_ex="binance", short_ex="bybit", net=0.01):
    return {
        "coin": coin, "long_ex": long_ex, "short_ex": short_ex,
        "spread_hr": 0.0002, "net_over_hold": net, "capacity_usd": 20_000,
    }


BTC = ("BTC", "binance", "bybit")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db = root / "history.db"
        self.snapshots = root / "snapshots"
        self.snapshots.mkdir()

    def write_snapshot(self, timestamp, rows):
        (self.snapshots / f"{timestamp}.json").write_text(json.dumps(rows), encoding="utf-8")

    def test_backfill_uses_filename_timestamps_and_survives_reopening(self):
        self.write_snapshot(2800, [row()])
        self.write_snapshot(1000, [row()])
        with History(self.db, self.snapshots) as history:
            self.assertEqual(history.persistence()[BTC], Persistence(2, 0.5))
        with History(self.db, self.snapshots) as history:
            self.assertEqual(history.persistence()[BTC], Persistence(2, 0.5))
            history.record(4600, [row()])
            self.assertEqual(history.persistence()[BTC], Persistence(3, 1.0))

    def test_sleep_gap_breaks_a_positive_streak(self):
        for timestamp in (1000, 2800, 4600, 15400, 17200):
            self.write_snapshot(timestamp, [row()])
        with History(self.db, self.snapshots) as history:
            self.assertEqual(history.persistence()[BTC], Persistence(2, 0.5))

    def test_pair_change_breaks_streak_and_empty_latest_scan_clears_it(self):
        with History(self.db, self.snapshots) as history:
            history.record(1000, [row()])
            history.record(2800, [row(long_ex="bybit", short_ex="binance")])
            history.record(4600, [row()])
            self.assertEqual(history.persistence(), {BTC: Persistence(1, 0)})
            history.record(6400, [])
            self.assertEqual(history.persistence(), {})

    def test_zero_net_breaks_streak_and_same_timestamp_is_immutable(self):
        with History(self.db, self.snapshots) as history:
            history.record(1000, [row()])
            history.record(2800, [row(net=0)])
            history.record(2800, [row(net=1)])
            self.assertEqual(history.persistence(), {})
            history.record(6400, [row()])
            history.record(10000, [row()])
            self.assertEqual(history.persistence()[BTC], Persistence(2, 1.0))
