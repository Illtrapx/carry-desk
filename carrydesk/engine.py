"""Carry Desk core: CMC derivative quotes -> net-of-fee carry and farming-cost rankings.

Convention: we go LONG on venue `a` and SHORT on venue `b`. With positive funding, shorts
are paid and longs pay, so the hourly funding we earn is  rate_b/h - rate_a/h.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import permutations

STABLE_QUOTES = {"USDT", "USDC", "FDUSD", "USDE"}
# Calibrated raw rates use each contract's native settlement period.
DEFAULT_INTERVAL_H = 8.0
INTERVAL_H = {"hyperliquid": 1.0}
DEFAULT_TAKER = 0.0005  # fallback only when CMC has no fee for a venue (flagged in output)


@dataclass(frozen=True)
class Perp:
    coin: str
    crypto_id: int
    exchange: str          # CMC exchange slug
    quote: str
    funding_rate: float    # raw CMC funding rate, before applying the configured period
    oi_usd: float
    vol_usd: float
    price: float
    native_interval_h: float | None = None

    def hourly_rate(self, overrides):
        hours = self.native_interval_h or INTERVAL_H.get(self.exchange, DEFAULT_INTERVAL_H)
        return self.funding_rate / overrides.get(self.exchange, hours)

    @property
    def interval_uncertain(self):
        return self.native_interval_h != INTERVAL_H.get(self.exchange, DEFAULT_INTERVAL_H)


@dataclass
class Opp:
    coin: str
    long_ex: str
    short_ex: str
    long_rate_hr: float
    short_rate_hr: float
    spread_hr: float       # net funding earned per hour, fraction of notional
    gross_apr: float
    fee_roundtrip: float   # open+close on both legs, fraction of notional
    fee_assumed: bool
    hold_hours: float
    net_over_hold: float   # after fees, fraction of notional
    breakeven_h: float
    capacity_usd: float
    cost_per_m_volume: float  # USD cost to generate $1M of traded volume (negative = paid)
    interval_uncertain: bool = False


def opportunity_rows(opps):
    """Keep field names stable and serialize non-finite values as JSON nulls."""
    return [
        {key: (None if isinstance(value, float) and not math.isfinite(value) else value)
         for key, value in vars(opp).items()}
        for opp in opps
    ]


def parse_market_pairs(data, native_intervals=None, excluded=None):
    """CMC derivative market_pairs (by exchange OR by crypto) -> usable stable-quoted perps."""
    excluded = excluded if excluded is not None else Counter()
    out = []
    for mp in data.get("market_pairs", []):
        quote = (mp.get("market_pair_quote") or {}).get("symbol")
        if quote not in STABLE_QUOTES:
            excluded["non-stable quote"] += 1
            continue
        if mp.get("category") != "perpetual" or mp.get("outlier_detected") or mp.get("exclusions"):
            excluded["CMC exclusion or non-perpetual"] += 1
            continue
        ex = mp.get("exchange") or {"exchange_slug": data.get("exchange_slug")}
        rep = (mp.get("exchange_reported_quotes") or [{}])[0]
        usd = next((q for q in mp.get("quotes") or [] if q.get("convert_symbol") == "USD"), None)
        if usd is None or rep.get("funding_rate") is None or not ex.get("exchange_slug"):
            excluded["missing quote or rate"] += 1
            continue
        base = mp["market_pair_base"]
        hours = None
        native_quote = "USDC" if ex["exchange_slug"] == "hyperliquid" else "USDT"
        if native_intervals and quote == native_quote and mp.get("market_pair_symbol") == f"{base['symbol']}/{quote}":
            hours = native_intervals.get(base.get("exchange_symbol") or base["symbol"])
        out.append(Perp(
            coin=base["symbol"], crypto_id=base["crypto_id"], exchange=ex["exchange_slug"],
            quote=quote, funding_rate=float(rep["funding_rate"]),
            oi_usd=float(usd.get("open_interest") or 0), vol_usd=float(usd.get("volume_24h") or 0),
            price=float(usd.get("price") or 0), native_interval_h=hours,
        ))
    return out


def parse_fees(data):
    """/v5/exchange/derivatives/list -> {slug: (maker, taker)} as fractions.
    CMC fee values are in percent (0.04 == 0.04%)."""
    fees = {}
    for e in data.get("exchanges", []):
        q = (e.get("quotes") or [{}])[0]
        fees[e["exchange_slug"]] = tuple(
            float(q[field]) / 100 if q.get(field) is not None else None
            for field in ("maker_fees", "taker_fees")
        )
    return fees


def dedupe(perps):
    """One row per (coin, exchange): keep the deepest market (highest open interest)."""
    best = {}
    for p in perps:
        k = (p.crypto_id, p.exchange)
        if k not in best or p.oi_usd > best[k].oi_usd:
            best[k] = p
    return list(best.values())


def _fee(slug, fees, maker):
    fee = fees.get(slug, (None, None))[0 if maker else 1]
    if fee is None:
        return DEFAULT_TAKER, True
    return fee, False


def pair_opps(venues, fees, intervals, hold_hours, size_frac, maker):
    for a, b in permutations(venues, 2):
        ha = a.hourly_rate(intervals)
        hb = b.hourly_rate(intervals)
        spread = hb - ha
        fa, assumed_a = _fee(a.exchange, fees, maker)
        fb, assumed_b = _fee(b.exchange, fees, maker)
        fee_rt = 2 * (fa + fb)  # each leg is opened and closed once
        net = spread * hold_hours - fee_rt
        yield Opp(
            coin=a.coin, long_ex=a.exchange, short_ex=b.exchange,
            long_rate_hr=ha, short_rate_hr=hb, spread_hr=spread, gross_apr=spread * 24 * 365,
            interval_uncertain=a.interval_uncertain or b.interval_uncertain,
            fee_roundtrip=fee_rt, fee_assumed=assumed_a or assumed_b, hold_hours=hold_hours,
            net_over_hold=net, breakeven_h=(fee_rt / spread if spread > 0 else math.inf),
            capacity_usd=size_frac * min(a.oi_usd, b.oi_usd),
            cost_per_m_volume=-net / 4 * 1e6,  # one cycle trades 4x notional (2 legs x open+close)
        )


def rank(perps, fees, hold_hours=72.0, top=20, intervals=None, min_oi=2e6, min_vol=5e6,
         size_frac=0.01, min_capacity=0.0, maker=False, include_uncertain=False, excluded=None):
    """Best (long venue, short venue) pair per coin, ranked by net result over `hold_hours`.

    Carry mode and farming mode are the same math at different horizons: a long hold shows
    funding edge, a short hold (hours) shows the fee-dominated cost of churning volume.
    """
    excluded = excluded if excluded is not None else Counter()
    eligible = []
    for p in perps:
        if not include_uncertain and p.interval_uncertain:
            reason = "interval unknown" if p.native_interval_h is None else "interval non-default"
            excluded[reason] += 1
            continue
        eligible.append(p)
    unique = dedupe(eligible)
    excluded["duplicate market"] += len(eligible) - len(unique)
    by_coin = defaultdict(list)
    for p in unique:
        if not (p.oi_usd >= min_oi and p.vol_usd >= min_vol):
            excluded["below min OI or volume"] += 1
            continue
        by_coin[p.crypto_id].append(p)
    best = []
    for venues in by_coin.values():
        cands = [o for o in pair_opps(venues, fees, intervals or {}, hold_hours, size_frac, maker)
                 if o.capacity_usd >= min_capacity]
        if cands:
            best.append(max(cands, key=lambda o: o.net_over_hold))
    best.sort(key=lambda o: o.net_over_hold, reverse=True)
    return best[:top]
