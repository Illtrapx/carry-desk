# Carry Desk

Compare perpetual funding across Binance, Bybit and Hyperliquid. Carry Desk pairs a long position on one exchange with a short on another, estimates the return after opening and closing fees, and tracks how long the same pair has stayed positive.
Carry Desk verifies all three venue feeds. Bybit funding and interval checks use `api.bytick.com`.

## Run it

Use Python 3.9 or newer from the repository root. All commands use the standard library. Start with the labelled synthetic fixture, which needs no credentials.

```sh
python3 -m unittest discover -s tests
python3 -m carrydesk scan --demo
python3 -m carrydesk serve --demo
```

Open [the dashboard](http://127.0.0.1:8000) and stop it with Ctrl-C. For live data, set `CMC_PRO_API_KEY` through your shell or secret manager. In Bash or zsh, this prompt keeps the value out of shell history.

```sh
printf 'CMC key (hidden) '
read -rs CMC_PRO_API_KEY
export CMC_PRO_API_KEY
printf '\n'
python3 -m carrydesk probe --coin BTC
python3 -m carrydesk scan --hold 72 --top 20
python3 -m carrydesk farm --hold 4 --maker
python3 -m carrydesk serve
```

The dashboard refreshes every minute. Switch between Carry and Farm, change the hold time, or compare maker and taker fees. [The JSON feed](http://127.0.0.1:8000/api/opps?mode=carry&hold=72&fees=taker) accepts `mode=carry|farm`, `hold` in hours and `fees=maker|taker`. Views share a cached market snapshot. The dashboard reads collector streaks from SQLite in read-only mode. `--no-record` is accepted explicitly and is always in effect. Changing a control recalculates the current estimate without affecting collector history.

## Data flow

```text
CMC derivatives API --> cmc.py --> evidence/
                          |
Native interval feeds ----+--> engine.rank
                                   |
              +--------------------+----------------------+
              v                    v                      v
          scan / farm         dashboard                 watch
              |                    ^                      |
    collect / scan --json         |                      |
              v                    |                      v
         snapshots/*.json ----> store.py <------------- poll
                                   |                      |
                                   v                      v
                               history.db -----------> alert gate
                                   |                      |
                               read-only              stdout / Telegram
                                   |
                                   +--> dashboard streaks
```

## Collector, alerts and history

Keep this command running to collect live snapshots every 30 minutes. It records successful polls in SQLite, writes epoch-named JSON files and logs one summary per poll. It skips failed polls and stops cleanly on SIGTERM.

```sh
python3 -m carrydesk collect --interval 1800 --out snapshots/
```

For Linux, [the systemd user unit](deploy/carrydesk-collector.service) expects a checkout at `~/carry-desk`. Adjust the working directory if needed. With the key already exported in your shell, install and start the unit.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/carrydesk-collector.service ~/.config/systemd/user/
systemctl --user import-environment CMC_PRO_API_KEY
systemctl --user daemon-reload
systemctl --user enable --now carrydesk-collector.service
journalctl --user -u carrydesk-collector.service -f
```

Run `watch` separately for alerts.

```sh
python3 -m carrydesk watch --once --min-persist 1
python3 -m carrydesk watch --interval 60 --alert-net 0.001 --min-capacity 10000 --min-persist 2 --cooldown 3600
```

Both commands read live markets, record observations and print qualifying alerts locally. `--alert-net` is a fraction over the 72-hour hold, so `0.001` means 0.1% after taker fees. Capacity is USD per leg. Thresholds include equality. An alert requires all three thresholds. Cooldown is in seconds per coin and directed venue pair, resets on restart and starts after successful delivery or a dry-run print.

For actual delivery, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in the environment and run `python3 -m carrydesk watch --live`. The default thresholds match the second example. Ctrl-C stops the loop.

`store.py` imports epoch-named `snapshots/*.json` from earlier scans, then records live scans in the ignored SQLite file `history.db`. A timestamp identifies a single poll, even on reimport. A streak counts consecutive positive net returns for the same coin, long venue and short venue. A missing pair in a successful poll, a nonpositive result or a gap longer than twice the median polling interval breaks the streak. Failed and empty polls are skipped, so they affect persistence only when they cause a long gap. Stable hours measure elapsed time from the first positive poll to the latest. A single observation spans zero hours.

Only live `collect`, `scan --json` exports and `watch` record collector polls. A narrower scan, a different hold time or a change in polling cadence can change streaks. Use consistent settings for comparable observations. For databases from older versions, whole-second timestamps identify the old JSON exports. Untagged fractional timestamps are excluded from streaks and the median interval because earlier dashboard versions also used them. Historical rows stay in the database.

## Reading the estimates

```text
hourly rate   = venue funding rate / settlement interval in hours
spread        = short hourly rate - long hourly rate
fees          = 2 * (long fee + short fee)
net           = spread * hold hours - fees
breakeven     = fees / spread, for a positive spread
cost per $1M  = -net * 1,000,000 / 4
capacity      = 1% of the smaller USD open interest
```

Opening and closing both legs generates four times the per-leg notional in traded volume. A negative Farm cost means estimated funding exceeds fees. Gross APR annualizes the current spread without compounding. The CLI and watcher use liquidity floors of $2 million in open interest and $5 million in daily volume. The dashboard includes thin markets and marks gross APR above 500% or capacity below $10,000 as suspect. A missing selected fee triggers a visible 5 basis point fallback for that venue.

## What the data supports

| CoinMarketCap endpoint | Use |
|---|---|
| `/v5/exchange/derivatives/list` | Venue fee schedules |
| `/v5/exchange/derivatives/market-pairs/list/latest` | Perpetual funding, USD open interest and volume by exchange |
| `/v5/cryptocurrency/derivatives/market-pairs/list/latest` | Probe and calibration across venues for one asset |

The [CMC derivatives API](https://coinmarketcap.com/api/documentation/pro-api-reference/derivatives/) gives centralized and decentralized venues a common format. A single market request covers many contracts. [Saved calls](evidence/calls.log) show request parameters and credits. The client keeps trimmed responses locally under `evidence/`. Git tracks the call log, the submission scan extract and [five representative responses](docs/evidence-samples/). Git ignores the per-call JSON files. The parser converts fee percentage points to fractions and selects the USD quote explicitly.

**Funding intervals.** CMC returns a rate without a settlement interval. Run `python3 -m carrydesk calibrate` to sample native feeds and compare timestamp-matched rates with CMC. The [calibration report](docs/FUNDING_CALIBRATION.md) shows that the sampled contracts tracked their native settlement periods. Each scan checks the interval again. Default rankings only use verified contracts at the expected venue period, hourly for Hyperliquid and every eight hours for Binance and Bybit. A missing feed or an unusual interval excludes that contract. The CLI's `--include-uncertain` option explicitly opts into flagged estimates. The `--exchanges` option selects a volume-ranked venue list, which can omit verified venues.

**History.** These endpoints provide latest quotes without a funding-history endpoint. Local observations make persistence measurable from collection time onward. Historical gaps cannot be reconstructed from a current quote.

**Limits.** Future rates, slippage, order-book depth, liquidation, stablecoin basis, VIP tiers and rebates can all change realized returns. Maker estimates assume fills. The capacity estimate is a liquidity proxy. The dashboard takes up to 200 ranked pairs and the CLI records the rows selected by `--top`.

See the [submission and demo script](docs/SUBMISSION.md).

## Public demo behind Caddy

On the machine running Caddy, keep Carry Desk on loopback and use a ten-minute upstream cache.

```sh
python3 -m carrydesk serve --host 127.0.0.1 --cache-ttl 600
```

In your Caddyfile, replace `carry.example.com` with your domain.

```caddyfile
carry.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

The dashboard and its JSON feed accept GET and HEAD. Market views share one refresh per cache window per process, including after an upstream failure. Requests can still refresh the interface every minute. The displayed timestamp identifies the snapshot currently in use. Keep the CMC key in the server process environment.

## Optional local MCP server

Configure a stdio client to launch this command from the repository root with the existing `CMC_PRO_API_KEY` environment variable.

```sh
python3 -m carrydesk.mcp_server
```

`best_carry(coin, hold_hours)` returns the top pair for a symbol, if available. `cheapest_volume(hold_hours)` returns up to ten pairs ranked by cost per $1 million of volume. Both use taker fees and the CLI liquidity floors. Add `--demo` for the labelled offline fixture.
