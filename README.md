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

## Live data verification

- **Funding rates use the native contract period on the three sampled venues.**
  Run `python3 -m carrydesk calibrate` with the CMC key set. It samples public venue data
  for three minutes, then requests BTC, ETH, SOL, XRP, DOGE and HYPE perpetuals from CMC.
  All 18 signed ratios fit 1 within 20% with timestamps at most 20 seconds apart. Binance
  HYPE/USDT matched its four-hour rate exactly. Hyperliquid's hourly ratios ranged from
  0.887 to 1.0035. [Timestamped calibration](docs/FUNDING_CALIBRATION.md)
- Live scans check native periods for matching contracts on Binance, Bybit and Hyperliquid.
  Rankings divide the CMC rate by that period. Contracts with a missing interval or a
  period outside the venue default (1h on Hyperliquid, 8h on Binance and Bybit) are marked
  **interval uncertain** and excluded by default. This includes venues without a native
  interval feed. `--include-uncertain` shows estimates using the observed interval when
  available and the venue default otherwise. `--intervals` supplies an explicit venue-level
  calculation override. [Binance funding adjustments](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-Info) · [Bybit tickers](https://bybit-exchange.github.io/docs/v5/market/tickers) · [Hyperliquid funding](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)
- **Fees use percentage points.** CMC returned `0.02` maker and `0.05` taker for OKX,
  matching OKX's published 0.02% and 0.05%. The parser divides the fields by 100 before
  calculating the round-trip cost. [OKX trading fee rules](https://www.okx.com/help/trading-fee-rules-faq)
- **Open interest and 24h volume are currency-converted notionals.** A live Binance
  `convert=USD,EUR` response returned BTC/USDT open interest of about $5.365B and €4.943B,
  and 24h volume of about $21.345B and €19.664B. The parser selects the entry tagged USD.
  The request and response sample are in [evidence/](evidence/).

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
