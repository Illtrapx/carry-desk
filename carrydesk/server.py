"""Serve the dashboard and its cached opportunity feed over HTTP."""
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


class MarketUnavailable(RuntimeError):
    pass


def demo_streaks(perps, fees, timestamp):
    """Build labelled synthetic persistence from repeated fixture rankings."""
    history = store.History(":memory:", snapshots=None)
    history.__enter__()
    try:
        rows = engine.opportunity_rows(rank(perps, fees))
        for offset in (7200, 3600, 0):
            history.record(timestamp - offset, rows)
        return history.persistence()
    finally:
        history.__exit__(None, None, None)


class Dashboard:
    def __init__(self, load, demo=False, history_path=store.HISTORY_PATH,
                 cache_ttl=REFRESH_SECONDS):
        self.load = load
        self.demo = demo
        self.history_path = history_path
        self.lock = Lock()
        self.cache_ttl = cache_ttl
        self.cached = None
        self.stale = False
        self.refresh_after = -math.inf

    def market_snapshot(self):
        # Keep simultaneous HTTP requests from spending credits on the same refresh.
        with self.lock:
            if time.monotonic() >= self.refresh_after:
                try:
                    self.cached = self.refresh()
                    self.stale = False
                except (CMCError, OSError, sqlite3.Error, ValueError, KeyError, TypeError, OverflowError):
                    # Keep the last good snapshot so the dashboard can mark it stale.
                    self.stale = self.cached is not None
                finally:
                    # During an outage, callers share the same retry window.
                    self.refresh_after = time.monotonic() + self.cache_ttl
            if self.cached is None:
                raise MarketUnavailable
            return self.cached

    def refresh(self):
        perps, fees = self.load()
        return perps, fees, time.time()

    def opportunities(self, mode, hold, maker):
        perps, fees, timestamp = self.market_snapshot()
        if self.demo:
            streaks = demo_streaks(perps, fees, timestamp)
        else:
            streaks = store.read_persistence(self.history_path)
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
        age = max(0.0, time.time() - timestamp)
        return {
            "mode": mode,
            "hold_hours": hold,
            "fees": "maker" if maker else "taker",
            "demo": self.demo,
            "stale": self.stale or age > max(self.cache_ttl * 2, REFRESH_SECONDS * 2),
            "updated_at": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
            "opportunities": rows,
        }


def query_options(query):
    try:
        params = parse_qs(query, keep_blank_values=True, max_num_fields=16)
    except ValueError:
        raise ValueError("Too many query parameters.") from None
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
        def version_string(self):
            return "CarryDesk"

        def log_message(self, *_):
            # URLs and request lines can contain caller-supplied secrets.
            pass

        def send_error(self, code, message=None, explain=None):
            if code == 501:
                code = 405
            self.close_connection = True
            self.send_json(code, {"error": self.responses.get(code, ("Request failed",))[0]})

        def send_body(self, status, media_type, body):
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 405:
                self.send_header("Allow", "GET, HEAD")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def send_json(self, status, body):
            self.send_body(status, "application/json; charset=utf-8",
                           json.dumps(body, allow_nan=False).encode("utf-8"))

        def do_GET(self):
            try:
                url = urlsplit(self.path)
            except ValueError:
                self.send_error(400)
                return
            if url.path == "/":
                try:
                    html = Path(__file__).with_name("dashboard.html").read_bytes()
                except OSError:
                    self.send_error(500)
                    return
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
            except (MarketUnavailable, sqlite3.Error, ArithmeticError, ValueError, TypeError):
                self.send_json(503, {"error": "Market data is unavailable. Try again later."})
                return
            self.send_json(200, data)

        do_HEAD = do_GET

    return Handler


def serve(load, demo=False, host=HOST, cache_ttl=REFRESH_SECONDS, port=PORT):
    dashboard = Dashboard(load, demo, cache_ttl=cache_ttl)
    with ThreadingHTTPServer((host, port), handler_for(dashboard)) as server:
        print(f"Carry Desk{' demo' if demo else ''} running at http://{host}:{port}", flush=True)
        if demo:
            print("# DEMO: synthetic data, not live market data", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
