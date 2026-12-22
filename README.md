# Carry Desk

Carry Desk compares perpetual funding across Binance, Bybit and Hyperliquid. It pairs a long on one exchange with a short on another, estimates the return after opening and closing fees, and tracks how long the same pair has stayed positive.

![Carry Desk demo dashboard on desktop, labelled as synthetic data](docs/screenshots/dashboard-desktop.png)

![Carry Desk demo dashboard at phone width, with the same synthetic label](docs/screenshots/dashboard-mobile.png)

The screenshots above are the labelled synthetic demo. Those figures are invented. Live rankings use CoinMarketCap derivatives data.

## Quick start

Python 3.9 or newer. Runtime uses the standard library only. From the repository root:

```sh
python3 -m unittest discover -s tests
python3 -m carrydesk scan --demo
python3 -m carrydesk serve --demo
```

Open [the dashboard](http://127.0.0.1:8000) and stop it with Ctrl-C. Demo mode needs no API key. The dashboard explains Carry versus Farm, works on a phone-width screen, and supports light mode, dark mode and keyboard use.

Optional install, still with no runtime dependencies:

```sh
python3 -m pip install .
carrydesk scan --demo
```

## Live data

Set `CMC_PRO_API_KEY` through your shell or secret manager. In Bash or zsh, this prompt keeps the value out of shell history.

```sh
printf 'CMC key (hidden) '
read -rs CMC_PRO_API_KEY
export CMC_PRO_API_KEY
printf '\n'
python3 -m carrydesk probe --coin BTC
python3 -m carrydesk scan --hold 72 --top 20
python3 -m carrydesk farm --hold 4 --maker
python3 -m carrydesk serve
python3 -m carrydesk history
```

The dashboard refreshes every minute. Switch between Carry and Farm, change the hold time, or compare maker and taker fees. [The JSON feed](http://127.0.0.1:8000/api/opps?mode=carry&hold=72&fees=taker) accepts `mode=carry|farm`, `hold` in hours and `fees=maker|taker`. Views share a cached market snapshot. If a refresh fails after a successful load, the last snapshot stays visible and is marked stale. The dashboard reads collector streaks from SQLite in read-only mode. `--no-record` is accepted explicitly and is always in effect. Changing a control recalculates the current estimate without affecting collector history.

`serve` also accepts `--host`, `--port` and `--cache-ttl`.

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
python3 -m carrydesk watch --demo --once --min-persist 1 --alert-net 0 --min-capacity 0
```

Live `watch` reads markets, records observations and prints qualifying alerts locally. `--alert-net` is a fraction over the 72-hour hold, so `0.001` means 0.1% after taker fees. Capacity is USD per leg. Thresholds include equality. An alert requires all three thresholds. Cooldown is in seconds per coin and directed venue pair, resets on restart and starts after successful delivery or a dry-run print. `--demo` uses the synthetic fixture, keeps history in memory and cannot send Telegram alerts.

For actual delivery, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in the environment and run `python3 -m carrydesk watch --live`. The default thresholds match the second example. Ctrl-C stops the loop.

`store.py` imports epoch-named `snapshots/*.json` from earlier scans, then records live scans in the ignored SQLite file `history.db`. A timestamp identifies a single poll, even on reimport. A streak counts consecutive positive net returns for the same coin, long venue and short venue. A missing pair in a successful poll, a nonpositive result or a gap longer than twice the median polling interval breaks the streak. Failed and empty polls are skipped, so they affect persistence only when they cause a long gap. Stable hours measure elapsed time from the first positive poll to the latest. A single observation spans zero hours. `python3 -m carrydesk history` prints the current streaks.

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

The [CMC derivatives API](https://coinmarketcap.com/api/documentation/pro-api-reference/derivatives/) gives centralized and decentralized venues a common format. A single market request covers many contracts. [Saved calls](evidence/calls.log) show request parameters and credits. The client keeps trimmed responses locally under `evidence/`. Git tracks the call log, the submission scan extract and [five representative responses](docs/evidence-samples/). Git ignores the per-call JSON files. The parser converts fee percentage points to fractions and selects the USD quote explicitly. Carry Desk verifies all three venue feeds. Bybit funding and interval checks use `api.bytick.com`.

**Funding intervals.** CMC returns a rate without a settlement interval. Run `python3 -m carrydesk calibrate` to sample native feeds and compare timestamp-matched rates with CMC. The [calibration report](docs/FUNDING_CALIBRATION.md) shows that the sampled contracts tracked their native settlement periods. Each scan checks the interval again. Default rankings only use verified contracts at the expected venue period, hourly for Hyperliquid and every eight hours for Binance and Bybit. A missing feed or an unusual interval excludes that contract. The CLI's `--include-uncertain` option explicitly opts into flagged estimates. The `--exchanges` option selects a volume-ranked venue list, which can omit verified venues.

**History.** These endpoints provide latest quotes without a funding-history endpoint. Local observations make persistence measurable from collection time onward. Historical gaps cannot be reconstructed from a current quote.

**Limits.** Future rates, slippage, order-book depth, liquidation, stablecoin basis, VIP tiers and rebates can all change realized returns. Maker estimates assume fills. The capacity estimate is a liquidity proxy. The dashboard takes up to 200 ranked pairs and the CLI records the rows selected by `--top`. Carry Desk is an analysis tool. It does not place orders.

See the [submission and demo script](docs/SUBMISSION.md).

## Public demo

The public demo needs no API key. It serves the labelled synthetic fixture through the same ranking code as live mode. [Deployment notes](docs/PUBLIC_DEMO.md) cover loopback hosting and a Caddy reverse proxy. This repository does not deploy the demo.

```sh
python3 -m carrydesk serve --demo --host 127.0.0.1 --port 8000 --cache-ttl 600
```

A live public dashboard still needs `CMC_PRO_API_KEY` in the server process environment. Keep that process on loopback if you put it behind Caddy.

## Optional local MCP server

Configure a stdio client to launch this command from the repository root with the existing `CMC_PRO_API_KEY` environment variable.

```sh
python3 -m carrydesk.mcp_server
```

`best_carry(coin, hold_hours)` returns the top pair for a symbol, if available. `cheapest_volume(hold_hours)` returns up to ten pairs ranked by cost per $1 million of volume. Both use taker fees and the CLI liquidity floors. Add `--demo` for the labelled offline fixture.

## License

This repository does not include a license file. Kartik has not chosen one yet.
