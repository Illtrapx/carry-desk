"""Persist live scan results and measure uninterrupted positive carry."""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from statistics import median

PROJECT_DIR = Path(__file__).resolve().parent.parent
HISTORY_PATH = PROJECT_DIR / "history.db"
SNAPSHOT_DIR = PROJECT_DIR / "snapshots"

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    timestamp REAL PRIMARY KEY NOT NULL
);
CREATE TABLE IF NOT EXISTS opportunities (
    timestamp REAL NOT NULL REFERENCES snapshots(timestamp),
    coin TEXT NOT NULL,
    long_ex TEXT NOT NULL,
    short_ex TEXT NOT NULL,
    spread_hr REAL NOT NULL,
    net_over_hold REAL NOT NULL,
    capacity_usd REAL NOT NULL,
    PRIMARY KEY (timestamp, coin, long_ex, short_ex)
);
"""


@dataclass(frozen=True)
class Persistence:
    polls: int = 0
    stable_hours: float = 0.0


class History:
    def __init__(self, path=HISTORY_PATH, snapshots=SNAPSHOT_DIR):
        self.path = path
        self.snapshots = Path(snapshots) if snapshots is not None else None

    def __enter__(self):
        self.db = sqlite3.connect(self.path, timeout=10)
        try:
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.executescript(SCHEMA)
            if self.snapshots is not None:
                self.backfill()
        except BaseException:
            self.db.close()
            raise
        return self

    def __exit__(self, *_):
        self.db.close()

    def backfill(self):
        """Read new epoch-named files. An unreadable file can be retried on the next run."""
        recorded = {timestamp for timestamp, in self.db.execute("SELECT timestamp FROM snapshots")}
        for path in self.snapshots.glob("*.json"):
            if not path.stem.isascii() or not path.stem.isdecimal():
                continue
            timestamp = int(path.stem)
            if timestamp in recorded:
                continue
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(rows, list) and any(isinstance(row, dict) and row.get("demo") for row in rows):
                    continue
                self.record(timestamp, rows)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                logging.warning("Skipping snapshot %s (%s)", path.name, type(exc).__name__)

    def record(self, timestamp, rows):
        """Store one scan atomically, including empty scans. A timestamp is immutable."""
        if not math.isfinite(timestamp) or timestamp < 0 or timestamp >= 2**53:
            raise ValueError("Invalid snapshot timestamp")
        if not isinstance(rows, list):
            raise ValueError("Expected an array of opportunity rows")
        pairs = {}
        for row in rows:
            pair = (row["coin"], row["long_ex"], row["short_ex"])
            metrics = tuple(float(row[name]) for name in ("spread_hr", "net_over_hold", "capacity_usd"))
            if not all(isinstance(part, str) and part for part in pair) or not all(map(math.isfinite, metrics)):
                raise ValueError("Invalid opportunity row")
            if pair not in pairs or metrics[1] > pairs[pair][1]:
                pairs[pair] = metrics
        with self.db:
            result = self.db.execute("INSERT OR IGNORE INTO snapshots VALUES (?)", (timestamp,))
            if result.rowcount:
                self.db.executemany(
                    "INSERT INTO opportunities VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ((timestamp, *pair, *metrics) for pair, metrics in pairs.items()),
                )

    def persistence(self):
        """Return positive streaks ending at the latest poll, by (coin, long, short)."""
        timestamps = [ts for ts, in self.db.execute("SELECT timestamp FROM snapshots ORDER BY timestamp DESC")]
        if not timestamps:
            return {}
        gaps = [later - earlier for later, earlier in zip(timestamps, timestamps[1:])]
        max_gap = 2 * median(gaps) if gaps else 0

        def positive_at(timestamp):
            return self.db.execute(
                """SELECT coin, long_ex, short_ex FROM opportunities
                   WHERE timestamp = ? AND net_over_hold > 0""",
                (timestamp,),
            )

        latest = timestamps[0]
        active = set(positive_at(latest))
        streaks = dict.fromkeys(active, Persistence(1, 0.0))
        for polls, (timestamp, gap) in enumerate(zip(timestamps[1:], gaps), start=2):
            if not active or gap > max_gap:
                break
            active.intersection_update(positive_at(timestamp))
            for pair in active:
                streaks[pair] = Persistence(polls, (latest - timestamp) / 3600)
        return streaks
