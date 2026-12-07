"""Serve the dashboard and its cached opportunity feed on loopback."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from . import engine, store
from .cmc import CMCError

HOST, PORT = "127.0.0.1", 8000
REFRESH_SECONDS = 60
CARRY_HOLD = 72.0
FARM_HOLD = 4.0


def rank(perps, fees, hold=CARRY_HOLD, maker=False):
    # Let thin markets reach the UI so it can flag their capacity.
    return engine.rank(perps, fees, hold_hours=hold, maker=maker, top=200, min_oi=0, min_vol=0)


class Dashboard:
    def __init__(self, load, demo=False, history_path=store.HISTORY_PATH, snapshots=store.SNAPSHOT_DIR):
        self.load = load
        self.demo = demo
        self.history_path = history_path
        self.snapshots = snapshots
        self.lock = Lock()
        self.cached = None
        self.refresh_after = 0.0

    def market_snapshot(self):
        # Keep simultaneous HTTP requests from spending credits on the same refresh.
        with self.lock:
            if time.monotonic() >= self.refresh_after:
                perps, fees = self.load()
                timestamp = time.time()
                streaks = {}
                if not self.demo:
                    with store.History(self.history_path, self.snapshots) as history:
                        history.record(timestamp, engine.opportunity_rows(rank(perps, fees)))
                        streaks = history.persistence()
                self.cached = perps, fees, timestamp, streaks
                self.refresh_after = time.monotonic() + REFRESH_SECONDS
            return self.cached

    def opportunities(self, mode, hold, maker):
        perps, fees, timestamp, streaks = self.market_snapshot()
        rows = engine.opportunity_rows(rank(perps, fees, hold, maker))
        for row in rows:
            pair = (row["coin"], row["long_ex"], row["short_ex"])
            row.update(asdict(streaks.get(pair, store.Persistence())))
            reasons = []
            if row["gross_apr"] is not None and row["gross_apr"] > 5.0:
                reasons.append("Gross APR above 500%")
            if row["capacity_usd"] is not None and row["capacity_usd"] < 10_000:
                reasons.append("Capacity below $10,000")
            row["suspect"] = bool(reasons)
            row["suspect_reasons"] = reasons
        return {
            "mode": mode,
            "hold_hours": hold,
            "fees": "maker" if maker else "taker",
            "demo": self.demo,
            "updated_at": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
            "opportunities": rows,
        }


def query_options(query):
    params = parse_qs(query, keep_blank_values=True)
    mode = params.get("mode", ["carry"])[0]
    fees = params.get("fees", ["taker"])[0]
    if mode not in ("carry", "farm") or fees not in ("maker", "taker"):
        raise ValueError("Choose carry or farm mode and maker or taker fees.")
    hold = params.get("hold", [CARRY_HOLD if mode == "carry" else FARM_HOLD])[0]
    try:
        hold = float(hold)
        if math.isfinite(hold) and hold > 0:
            return mode, hold, fees == "maker"
    except ValueError:
        pass
    raise ValueError("Hold hours must be a positive number.")


def handler_for(dashboard):
    class Handler(BaseHTTPRequestHandler):
        def send_body(self, status, media_type, body):
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def send_json(self, status, body):
            self.send_body(status, "application/json; charset=utf-8",
                           json.dumps(body, allow_nan=False).encode("utf-8"))

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                html = Path(__file__).with_name("dashboard.html").read_bytes()
                self.send_body(200, "text/html; charset=utf-8", html)
                return
            if url.path != "/api/opps":
                self.send_json(404, {"error": "Page not found."})
                return
            try:
                options = query_options(url.query)
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
                return
            try:
                data = dashboard.opportunities(*options)
            except CMCError as exc:
                missing_key = str(exc).startswith("Set CMC_PRO_API_KEY")
                message = ("Set CMC_PRO_API_KEY or restart with --demo." if missing_key
                           else "CMC could not refresh market data. Check the API key and CMC limits.")
                self.send_json(503, {"error": message})
                return
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, OverflowError) as exc:
                self.log_error("Dashboard refresh failed (%s)", type(exc).__name__)
                self.send_json(503, {"error": "Market data is unavailable. Check the connection and try again."})
                return
            self.send_json(200, data)

    return Handler


def serve(load, demo=False):
    with ThreadingHTTPServer((HOST, PORT), handler_for(Dashboard(load, demo))) as server:
        print(f"Carry Desk{' demo' if demo else ''} running at http://{HOST}:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
