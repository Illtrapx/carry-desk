# Carry Desk

**Cross-venue funding carry for perpetuals, net of fees, from CoinMarketCap derivatives data.**

Perp funding differs between exchanges. Long where funding is low, short where it is high, and
you collect the difference while staying market-neutral. Most screeners stop at the raw rate gap.
Carry Desk subtracts what it actually costs to get in and out, and tells you how long you must
hold before the trade pays for itself.

It has two views of the same math:

- `scan`: best long/short venue pair per coin, gross APR, **net return after fees**, breakeven hours.
- `farm`: **cost in USD to generate $1M of traded volume** with a hedged pair. Useful for anyone
  farming points or volume on perp venues, where fees and funding drag decide what is worth doing.

## Quick start

```bash
export CMC_PRO_API_KEY=...          # your own key; never commit it
python3 -m carrydesk probe          # FIRST: check raw funding/fee units on live data
python3 -m carrydesk scan           # best carry, held 72h
python3 -m carrydesk farm           # cheapest volume, 4h per cycle
python3 -m carrydesk scan --demo    # synthetic data, no key needed
python3 -m unittest discover -s tests
```

Python 3.9+, standard library only.

## Method

Long on venue `a`, short on venue `b`. Positive funding means shorts are paid.

```
hourly_rate(v) = funding_rate(v) / funding_interval_hours(v)
spread_per_hour = hourly_rate(b) - hourly_rate(a)
fees            = 2 * (fee(a) + fee(b))          # both legs opened and closed once
net_over_hold   = spread_per_hour * hold_hours - fees
breakeven_hours = fees / spread_per_hour
cost_per_$1M    = -net_over_hold / 4 * 1e6       # one cycle trades 4x notional
capacity        = 1% of the smaller open interest of the two venues
```

Sanity check (unit-tested): zero funding spread and 5 bps taker fees cost $500 per $1M of volume.

## CMC API endpoints used

| Endpoint | Used for |
|---|---|
| `/v5/exchange/derivatives/list` | top derivatives venues, maker/taker fees |
| `/v5/exchange/derivatives/market-pairs/list/latest` | per-venue perp markets: funding rate, open interest, volume, price |
| `/v5/cryptocurrency/derivatives/market-pairs/list/latest` | `probe`: one coin across all venues (CEX and DEX) |

Every real call is saved to `evidence/` (request, status, credit count, trimmed response; the API
key is never written). `evidence/calls.log` is the call history.

## Assumptions to verify (`probe` prints the raw values)

1. **Funding interval.** CMC documents no interval field. We assume 8h by default and 1h for
   Hyperliquid. Override with `--intervals file.json`, e.g. `{"hyperliquid": 8}`.
2. **Fee units.** We read `maker_fees` / `taker_fees` as percent (0.04 = 0.04%).
3. **Open interest and volume in USD.** We read them from the converted `quotes[]` object.

## Limits

- Funding is a snapshot (CMC's derivatives endpoints are latest-only, cached 60 seconds). Rates
  move; the ranking shows today's edge, not a forecast.
- No order-book depth, so slippage is not modelled. Open interest and volume floors are the proxy.
- Venue-level base fees only; VIP tiers and rebates are not modelled.
- Venues quote in different stablecoins (USDT, USDC); collateral basis is ignored.

## Where the API helped and where it got in the way

- One call per venue returns every perp with funding, open interest and volume, so a scan across
  8 venues costs only a handful of credits.
- Covers CEX and DEX venues through the same schema (`center_type` filter).
- No funding interval field, no funding history, and no order-book depth in the derivatives
  endpoints. History would turn this from a snapshot into a persistence-aware signal.

## Roadmap

Dashboard, Telegram alerts when net carry crosses a threshold, and an MCP tool
(`best_carry(coin)`) so agents can query the ranking.
