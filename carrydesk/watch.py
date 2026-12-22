"""Poll verified markets, store observations, and optionally deliver Telegram alerts."""
import json
import math
import os
import sys
import time
from urllib.parse import urlencode
from urllib.request import urlopen

from . import engine, store
from .cmc import CMCError
from .diagnostics import ScanFailed


def telegram_sender():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise SystemExit("--live requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")

    def send(message):
        body = urlencode({"chat_id": chat_id, "text": message}).encode()
        with urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=body, timeout=15) as response:
            if json.load(response).get("ok") is not True:
                raise RuntimeError("Telegram rejected the alert.")

    return send


def poll(history, markets, args, send, last_sent, timestamp):
    opps = engine.rank(*markets, top=None)
    if not opps:
        raise ScanFailed("No eligible cross-venue pairs.")
    history.record(timestamp, engine.opportunity_rows(opps))
    streaks = history.persistence()
    for opp in opps:
        pair = (opp.coin, opp.long_ex, opp.short_ex)
        polls = streaks.get(pair, store.Persistence()).polls
        if (opp.net_over_hold < args.alert_net or opp.capacity_usd < args.min_capacity
                or polls < args.min_persist or timestamp - last_sent.get(pair, -math.inf) < args.cooldown):
            continue
        message = (f"{opp.coin} | long {opp.long_ex}, short {opp.short_ex} | "
                   f"net {opp.net_over_hold:.3%} over {opp.hold_hours:g}h | "
                   f"capacity ${opp.capacity_usd:,.2f} per leg | {polls} positive polls")
        if opp.fee_assumed:
            message += " | assumed fee"
        if args.live:
            try:
                send(message)
            except (OSError, RuntimeError, ValueError):
                print(f"Telegram delivery failed for {opp.coin}. Will retry if eligible.", file=sys.stderr)
                continue
        else:
            print(f"[dry-run] {message}", flush=True)
        last_sent[pair] = timestamp


def run(args, load):
    demo = getattr(args, "demo", False)
    if demo:
        print("# DEMO: synthetic data, not live market data", flush=True)
    elif not os.environ.get("CMC_PRO_API_KEY"):
        raise SystemExit("Set CMC_PRO_API_KEY to watch live markets.")
    send = telegram_sender() if args.live else None
    last_sent = {}
    print(f"Watching every {args.interval:g}s ({'live Telegram' if args.live else 'dry-run'}).", flush=True)
    history_path = ":memory:" if demo else store.HISTORY_PATH
    snapshots = None if demo else store.SNAPSHOT_DIR
    try:
        with store.History(history_path, snapshots) as history:
            while True:
                start = time.monotonic()
                try:
                    markets = load()
                    poll(history, markets, args, send, last_sent, time.time())
                except (CMCError, OSError, KeyError, ValueError) as exc:
                    if args.once:
                        raise SystemExit(f"Poll failed ({type(exc).__name__}).") from None
                    print(f"Poll failed ({type(exc).__name__}). Retrying next interval.", file=sys.stderr)
                if args.once:
                    return
                time.sleep(max(0, args.interval - (time.monotonic() - start)))
    except KeyboardInterrupt:
        return
