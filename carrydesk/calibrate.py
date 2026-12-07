"""Compare CMC and native funding snapshots of the same perpetual contracts."""
import json
import math
import time
from collections import defaultdict
from datetime import datetime, timezone
import sys
from urllib.request import Request, urlopen

from .cmc import CMC, CMCError

COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "HYPE")
VENUES = ("hyperliquid", "binance", "bybit")
PATH = "/v5/cryptocurrency/derivatives/market-pairs/list/latest"


def now():
    return datetime.now(timezone.utc)


def millis(value):
    return datetime.fromtimestamp(int(value) / 1000, timezone.utc)


def fetch(url, payload=None):
    data = json.dumps(payload).encode() if payload else None
    request = Request(url, data=data, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def hyperliquid():
    meta, contexts = fetch("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
    received = now()  # This endpoint omits a source timestamp.
    return {asset["name"]: (float(ctx["funding"]), 1, received)
            for asset, ctx in zip(meta["universe"], contexts) if not asset.get("isDelisted")}


def binance():
    base = "https://fapi.binance.com/fapi/v1/"
    hours = {row["symbol"]: int(row["fundingIntervalHours"]) for row in fetch(base + "fundingInfo")}
    rates = {}
    for row in fetch(base + "premiumIndex"):
        symbol = row["symbol"]
        if symbol.endswith("USDT") and row.get("lastFundingRate") and row.get("nextFundingTime"):
            # fundingInfo lists adjustments. Unadjusted contracts settle every 8h.
            rates[symbol[:-4]] = float(row["lastFundingRate"]), hours.get(symbol, 8), millis(row["time"])
    return rates


def bybit():
    body = fetch("https://api.bytick.com/v5/market/tickers?category=linear")
    if body["retCode"] != 0:
        raise ValueError(body["retMsg"])
    rates = {}
    for row in body["result"]["list"]:
        symbol = row["symbol"]
        if symbol.endswith("USDT") and row.get("fundingRate") and row.get("fundingIntervalHour"):
            rates[symbol[:-4]] = float(row["fundingRate"]), int(row["fundingIntervalHour"]), millis(body["time"])
    return rates


NATIVE_FEEDS = {"hyperliquid": hyperliquid, "binance": binance, "bybit": bybit}


def cmc_rates(data, coin):
    matches = {}
    for pair in data["market_pairs"]:
        venue = pair["exchange"]["exchange_slug"]
        quote = "USDC" if venue == "hyperliquid" else "USDT"
        if (venue not in VENUES or pair["category"] != "perpetual"
                or pair["market_pair_symbol"] != f"{coin}/{quote}"):
            continue
        for row in pair["exchange_reported_quotes"]:
            if row.get("convert_symbol") == "USD" and row.get("funding_rate") is not None:
                stamp = datetime.fromisoformat(row["last_updated"].replace("Z", "+00:00"))
                matches.setdefault(venue, []).append((float(row["funding_rate"]), stamp))
    return {v: rows[0] for v, rows in matches.items() if len(rows) == 1}


def verdict(observations):
    """Each usable observation is (venue, native interval hours, signed CMC/native ratio)."""
    controls = {v for v, h, _ in observations if h == 8}
    short = any(v != "hyperliquid" and h in (1, 4) for v, h, _ in observations)
    if (len(observations) != len(COINS) * len(VENUES) or not short
            or not {"binance", "bybit"} <= controls):
        return "Inconclusive. Coverage requires all 18 comparable rows, both 8h controls and a 1h or 4h centralized-exchange contract."
    for label, normalized in [("Raw per native period", False), ("Normalized to 8h", True)]:
        if all(abs(ratio / (8 / h if normalized else 1) - 1) <= 0.20
               for _, h, ratio in observations):
            return label + ". All comparable ratios fit within 20%."
    return "Inconclusive. The signed ratios disagree with both a raw rate and a common 8h rate across this sample."


def run():
    cmc = CMC()
    print("# Funding calibration\n")
    print(f"Started {now().isoformat(timespec='seconds')}. All times are UTC.\n")
    native = defaultdict(list)
    errors = set()
    # CMC may serve exchange quotes several minutes older than its HTTP response.
    # Collect native observations before asking CMC for its latest snapshot.
    print("Collecting native funding snapshots for three minutes…", file=sys.stderr)
    deadline = time.monotonic() + 180
    while True:
        for venue, loader in NATIVE_FEEDS.items():
            try:
                rates = loader()
                for coin in COINS:
                    if coin in rates:
                        native[coin, venue].append(rates[coin])
            except (OSError, ValueError, KeyError) as exc:
                errors.add(f"{venue}: {exc}")
        if time.monotonic() >= deadline:
            break
        time.sleep(8)
    print("| Coin | Venue | CMC rate | Native rate | Native interval h | CMC/native | CMC updated UTC | Native UTC |")
    print("|---|---|---:|---:|---:|---:|---|---|")
    usable = []
    for coin in COINS:
        try:
            data = cmc.get(PATH, crypto_symbol=coin, category="perpetual", convert="USD", limit=500)
            rates = cmc_rates(data, coin)
        except (CMCError, OSError, ValueError, KeyError) as exc:
            errors.add(f"CMC {coin}: {exc}")
            rates = {}
        for venue in VENUES:
            rate, stamp = rates.get(venue, (None, None))
            samples = native[coin, venue]
            if stamp and samples:
                native_rate, hours, native_stamp = min(samples, key=lambda sample: abs(sample[2] - stamp))
            else:
                native_rate, hours, native_stamp = samples[-1] if samples else (None, None, None)
            ratio = rate / native_rate if rate is not None and native_rate else None
            if ratio is not None and hours and math.isfinite(ratio):
                if abs((native_stamp - stamp).total_seconds()) <= 20:
                    usable.append((venue, hours, ratio))
            cells = [coin, venue, rate, native_rate, hours, round(ratio, 5) if ratio is not None else None,
                     stamp and stamp.isoformat(), native_stamp and native_stamp.isoformat()]
            print("| " + " | ".join("—" if x is None else str(x) for x in cells) + " |")
    print("\n" + verdict(usable))
    print(f"\n{len(usable)}/18 ratios eligible. CMC and native timestamps must be within 20 seconds of each other. "
          "A zero native rate has no defined ratio. Hyperliquid time is local receipt time. "
          "CMC uses BTC/USDC-style contracts on Hyperliquid and USDT contracts on Binance and Bybit.")
    for error in errors:
        print(error)
    print(f"\nFinished {now().isoformat(timespec='seconds')}. CMC credits: {cmc.credits}.")
