"""Collect live snapshots on a fixed interval."""
import signal
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import engine
from .diagnostics import ScanFailed, ScanReport


def run(interval, out, scan, save):
    output = Path(out)
    output.mkdir(parents=True, exist_ok=True)
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    prior = signal.signal(signal.SIGTERM, stop)
    try:
        while not stopping:
            start = time.monotonic()
            report = ScanReport()
            rows_kept = 0
            try:
                rows = engine.opportunity_rows(scan(report, top=200))
                timestamp = int(time.time())
                path = output / f"{timestamp}.json"
                if path.exists():
                    raise FileExistsError("A snapshot with this timestamp already exists.")
                save(path, rows, timestamp)
                rows_kept = len(rows)
                status = f"ok {path.name}"
            except ScanFailed as exc:
                status = f"skipped {exc}"
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                status = f"storage error ({type(exc).__name__})"
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print(f"{stamp} collect {status} | {report.summary(rows_kept)}", file=sys.stderr, flush=True)

            remaining = start + interval - time.monotonic()
            while not stopping and remaining > 0:
                time.sleep(min(remaining, 0.25))
                remaining = start + interval - time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, prior)
