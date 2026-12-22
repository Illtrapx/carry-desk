"""Probe live data, rank carry and volume costs, or open the Carry Desk dashboard."""
import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path

from . import calibrate, engine, sample, store
from .cmc import CMC, CMCError
from .diagnostics import INTERVAL_ERROR, ScanFailed, ScanReport
from . import server


def table(headers, rows):
    rows = [[str(c) for c in r] for r in rows]
    w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]
    line = lambda r: "  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip()
    return "\n".join([line(headers), line(["-" * x for x in w])] + [line(r) for r in rows])


def load(demo=False, exchanges=None, pairs=500, report=None, quiet=False):
    if demo:
        if not quiet:
            print("# DEMO: synthetic data, not live market data", file=sys.stderr)
        markets = sample.build()
        if report is not None:
            for perp in markets[0]:
                report.fetched[perp.exchange] = report.fetched.get(perp.exchange, 0) + 1
        return markets
    try:
        cmc = CMC()
        ex = cmc.get("/v5/exchange/derivatives/list", limit=exchanges or 100, sort="volume_24h")
        fees = engine.parse_fees(ex)
    except (CMCError, OSError, ValueError, KeyError, TypeError) as exc:
        if report is not None:
            report.venue_error("CoinMarketCap", "exchange list", exc)
        raise
    # The volume-ranked list can omit venues with verified native intervals.
    venues = (calibrate.VENUES if exchanges is None
              else [e["exchange_slug"] for e in ex["exchanges"]])
    perps = []
    for venue in venues:
        try:
            d = cmc.get("/v5/exchange/derivatives/market-pairs/list/latest",
                        exchange_slug=venue, category="perpetual", limit=pairs)
            count = len(d["market_pairs"])
        except (CMCError, OSError, ValueError, KeyError, TypeError) as exc:
            if report is not None:
                report.fetched[venue] = 0
                report.venue_error(venue, "CMC markets", exc)
            raise
        if report is not None:
            report.fetched[venue] = count
        native_intervals = {}
        if venue in calibrate.NATIVE_FEEDS:
            try:
                rates = calibrate.NATIVE_FEEDS[venue]()
                native_intervals = {coin: hours for coin, (_, hours, _) in rates.items()}
                if not native_intervals:
                    raise ValueError("Native feed returned no funding intervals.")
            except (OSError, KeyError, ValueError, TypeError) as exc:
                if report is None:
                    print(f"{venue}: interval uncertain ({exc})", file=sys.stderr)
                else:
                    report.venue_error(venue, INTERVAL_ERROR, exc)
        perps += engine.parse_market_pairs(d, native_intervals, report.excluded if report else None)
    if report is None:
        print(f"# {len(perps)} perps from {len(venues)} exchanges, {cmc.credits} credits used",
              file=sys.stderr)
    return perps, fees


def require_default_intervals(report):
    failed = [venue for venue, operation, _ in report.errors
              if venue in calibrate.VENUES and operation == INTERVAL_ERROR]
    if failed:
        raise ScanFailed("Default venue interval lookup failed for " + ", ".join(failed))


def watched_markets(demo=False):
    if demo:
        return load(demo=True, quiet=True)
    report = ScanReport()
    try:
        markets = load(report=report)
        require_default_intervals(report)
    except (CMCError, OSError, ValueError, KeyError, TypeError) as exc:
        print(report.summary(0), file=sys.stderr)
        raise ScanFailed("Could not load verified markets.") from exc
    return markets


def scan_opportunities(report, demo=False, exchanges=None, pairs=500, **rank_options):
    try:
        markets = load(demo, exchanges, pairs, report)
        opps = engine.rank(*markets, excluded=report.excluded, **rank_options)
    except (CMCError, OSError, ValueError, KeyError, TypeError) as exc:
        raise ScanFailed(f"Market scan failed ({type(exc).__name__}).") from exc
    require_default_intervals(report)
    if not opps:
        raise ScanFailed("No eligible cross-venue pairs.")
    return opps


def positive_hold(value):
    try:
        hours = float(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("hold hours must be a finite number greater than zero") from None
    if not math.isfinite(hours) or hours <= 0:
        raise argparse.ArgumentTypeError("hold hours must be a finite number greater than zero")
    return hours


def positive_top(value):
    try:
        top = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("top must be at least 1") from None
    if top < 1:
        raise argparse.ArgumentTypeError("top must be at least 1")
    return top


def run(args, farm):
    intervals = None
    if args.intervals:
        with open(args.intervals, encoding="utf-8") as file:
            intervals = json.load(file)
    options = dict(hold_hours=args.hold, top=args.top, intervals=intervals, min_oi=args.min_oi,
                   min_vol=args.min_vol, min_capacity=args.min_capacity, maker=args.maker,
                   include_uncertain=args.include_uncertain)
    report = ScanReport()
    opps = []
    try:
        opps = scan_opportunities(report, args.demo, args.exchanges, args.pairs, **options)
    except ScanFailed as exc:
        print(f"{'Farm' if farm else 'Scan'} failed. {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        print(report.summary(len(opps)), file=sys.stderr)
    rows = engine.opportunity_rows(opps)
    if args.json:
        path = Path(args.json)
        if farm or args.demo:
            write_snapshot(path, rows, args.demo)
        else:
            timestamp = time.time()
            resolved = path.resolve()
            if resolved.parent == store.SNAPSHOT_DIR and path.stem.isascii() and path.stem.isdecimal():
                timestamp = int(path.stem)
            save_collector_snapshot(path, rows, timestamp)
    if farm:
        print(f"Cheapest way to generate $1M of volume (hold {args.hold:g}h per cycle, "
              f"{'maker' if args.maker else 'taker'} fees)\n")
        print(table(["coin", "long", "short", "$/1M vol", "fees bps", "capacity $"],
                    [[o.coin, o.long_ex, o.short_ex, f"{o.cost_per_m_volume:,.0f}",
                      f"{o.fee_roundtrip * 1e4:.1f}{'*' if o.fee_assumed else ''}",
                      f"{o.capacity_usd:,.0f}"] for o in opps]))
    else:
        print(f"Best cross-venue carry, net of fees, held {args.hold:g}h\n")
        print(table(["coin", "long", "short", "gross APR", "fees bps", f"net/{args.hold:g}h", "breakeven h", "capacity $"],
                    [[o.coin, o.long_ex, o.short_ex, f"{o.gross_apr:.1%}",
                      f"{o.fee_roundtrip * 1e4:.1f}{'*' if o.fee_assumed else ''}",
                      f"{o.net_over_hold:.3%}",
                      "inf" if math.isinf(o.breakeven_h) else f"{o.breakeven_h:.1f}",
                      f"{o.capacity_usd:,.0f}"] for o in opps]))
    for o in opps:
        if o.interval_uncertain:
            print(f"{o.coin} ({o.long_ex}/{o.short_ex}): interval uncertain")
    if any(o.fee_assumed for o in opps):
        print("\n* fee not reported by CMC for a venue; 5 bps fallback applied")


def save_collector_snapshot(path, rows, timestamp):
    write_snapshot(path, rows, demo=False)
    with store.History() as history:
        history.record(timestamp, rows)


def write_snapshot(path, rows, demo):
    """Publish complete JSON files so a simultaneous backfill never sees a partial poll."""
    if demo:
        rows = [{**row, "demo": True} for row in rows]
    file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(file.name)
    try:
        with file:
            json.dump(rows, file, indent=2, allow_nan=False)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def probe(args):
    """Print raw values so you can confirm funding interval and fee units BEFORE trusting rankings."""
    cmc = CMC()
    d = cmc.get("/v5/cryptocurrency/derivatives/market-pairs/list/latest",
                crypto_symbol=args.coin, category="perpetual", limit=100)
    rows = []
    for mp in d["market_pairs"]:
        rep = (mp.get("exchange_reported_quotes") or [{}])[0]
        usd = next((q for q in mp.get("quotes") or [] if q.get("convert_symbol") == "USD"), {})
        rows.append([mp["exchange"]["exchange_slug"], mp["market_pair_symbol"], rep.get("funding_rate"),
                     rep.get("index_basis"), usd.get("open_interest"), usd.get("price"),
                     usd.get("volume_24h"), usd.get("convert_symbol"), rep.get("last_updated")])
    rows.sort(key=lambda r: -(r[4] or 0))
    print(f"{args.coin} perpetuals, raw values as returned by CMC:\n")
    print(table(["exchange", "pair", "funding_rate", "index_basis", "open_interest", "price",
                 "volume_24h", "quote_currency", "quote_updated"], rows[:25]))
    ex = cmc.get("/v5/exchange/derivatives/list", limit=8)
    print("\nRaw fee fields:")
    print(table(["exchange", "maker_fees", "taker_fees"],
                [[e["exchange_slug"], e["quotes"][0].get("maker_fees"), e["quotes"][0].get("taker_fees")]
                 for e in ex["exchanges"]]))
    print("\nCompare each CMC funding rate with the same contract and funding event at its venue."
          "\nCross-venue magnitudes cannot establish an interval or normalization factor."
          "\nCompare raw fees with venue fee schedules. The engine reads 0.04 as 0.04%.")
    print(f"\n{cmc.credits} credits used. Raw evidence saved in ./evidence/")


def show_history():
    streaks = store.read_persistence()
    if not streaks:
        print("No collector streaks yet. Run collect, watch, or scan --json to record live polls.")
        return
    rows = sorted(streaks.items(), key=lambda item: (-item[1].polls, item[0]))
    print(table(
        ["coin", "long", "short", "polls", "stable h"],
        [[coin, long_ex, short_ex, streak.polls, f"{streak.stable_hours:.2f}"]
         for (coin, long_ex, short_ex), streak in rows],
    ))


def main():
    p = argparse.ArgumentParser(prog="carrydesk", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calibrate", help="compare CMC and native funding periods")
    pr = sub.add_parser("probe", help="inspect live raw values (needs CMC_PRO_API_KEY)")
    pr.add_argument("--coin", default="BTC")
    dashboard = sub.add_parser("serve", help="open a local dashboard at http://127.0.0.1:8000")
    dashboard.add_argument("--host", default=server.HOST, help="address to bind (default: %(default)s)")
    dashboard.add_argument("--port", type=int, default=server.PORT, help="port to bind (default: %(default)s)")
    dashboard.add_argument("--cache-ttl", type=int, default=server.REFRESH_SECONDS,
                           help="seconds between upstream refreshes (default: %(default)s)")
    dashboard.add_argument("--no-record", action="store_true", default=True,
                           help="read collector history without writing (always enabled)")
    dashboard.add_argument("--demo", action="store_true", help="synthetic data, no API key")
    collect = sub.add_parser("collect", help="record live snapshots periodically")
    collect.add_argument("--interval", type=int, default=1800, help="seconds between polls (default: %(default)s)")
    collect.add_argument("--out", type=Path, default=store.SNAPSHOT_DIR, help="output directory (default: snapshots/)")
    watch = sub.add_parser("watch", help="watch live carry opportunities (dry-run by default)")
    watch.add_argument("--interval", type=float, default=60, help="seconds between polls")
    watch.add_argument("--alert-net", type=float, default=0.001, help="72h net fraction, e.g. 0.001 for 0.1%%")
    watch.add_argument("--min-capacity", type=float, default=10000, help="minimum USD per leg")
    watch.add_argument("--min-persist", type=int, default=2, help="consecutive positive snapshots")
    watch.add_argument("--cooldown", type=float, default=3600, help="seconds between alerts for the same pair")
    watch.add_argument("--once", action="store_true", help="poll once and exit")
    watch.add_argument("--demo", action="store_true", help="synthetic data, no API key; dry-run only")
    delivery = watch.add_mutually_exclusive_group()
    delivery.add_argument("--live", action="store_true", help="send qualifying alerts via Telegram")
    delivery.add_argument("--dry-run", action="store_true", help="print qualifying alerts (default)")
    sub.add_parser("history", help="print current collector streaks from history.db")
    for name, hold in (("scan", 72.0), ("farm", 4.0)):
        s = sub.add_parser(name, help="rank carry after fees" if name == "scan"
                           else "rank the cost of generating $1M of volume")
        s.add_argument("--demo", action="store_true", help="synthetic data, no API key")
        s.add_argument("--exchanges", type=int,
                       help="use top-N by volume (default: Binance, Bybit and Hyperliquid)")
        s.add_argument("--pairs", type=int, default=500, help="max pairs per exchange (1 credit / 250)")
        s.add_argument("--hold", type=positive_hold, default=hold, help="hours each position is held")
        s.add_argument("--top", type=positive_top, default=20)
        s.add_argument("--min-oi", type=float, default=2e6)
        s.add_argument("--min-vol", type=float, default=5e6)
        s.add_argument("--min-capacity", type=float, default=0.0, help="min USD size per leg (1%% of min OI)")
        s.add_argument("--include-uncertain", action="store_true", help="include unknown or non-default funding periods")
        s.add_argument("--maker", action="store_true", help="use maker instead of taker fees")
        s.add_argument("--intervals", help='JSON file {"exchange_slug": funding_interval_hours}')
        s.add_argument("--json", help="also write results to this JSON file")
    args = p.parse_args()
    try:
        if args.cmd == "calibrate":
            calibrate.run()
        elif args.cmd == "probe":
            probe(args)
        elif args.cmd == "history":
            show_history()
        elif args.cmd == "collect":
            from . import collector

            if args.interval < 1:
                p.error("--interval must be at least 1 second")
            collector.run(args.interval, args.out, scan_opportunities, save_collector_snapshot)
        elif args.cmd == "watch":
            from .watch import run as watch_markets

            if args.demo and args.live:
                p.error("--demo cannot send Telegram alerts")
            if not all(map(math.isfinite, (args.interval, args.alert_net, args.min_capacity, args.cooldown))):
                p.error("watch thresholds must be finite")
            if args.interval <= 0 or min(args.min_capacity, args.min_persist, args.cooldown) < 0:
                p.error("interval must be positive and capacity, persistence and cooldown nonnegative")
            watch_markets(args, lambda: watched_markets(demo=args.demo))
        elif args.cmd == "serve":
            if args.cache_ttl < 1:
                p.error("--cache-ttl must be at least 1 second")
            if not 1 <= args.port <= 65535:
                p.error("--port must be between 1 and 65535")
            server.serve(lambda: load(demo=args.demo, quiet=True), demo=args.demo, host=args.host,
                         port=args.port, cache_ttl=args.cache_ttl)
        else:
            run(args, farm=args.cmd == "farm")
    except CMCError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None
    except OSError as exc:
        if args.cmd != "serve":
            raise
        print(f"Could not start the dashboard ({exc}).", file=sys.stderr)
        raise SystemExit(1) from None
