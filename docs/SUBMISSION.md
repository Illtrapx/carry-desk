# Carry Desk

**Track** — Markets and Trading Tools

## DoraHacks description

A funding spread can look attractive until you account for how often each exchange settles and what it costs to open and close both legs. Carry Desk compares perpetual markets across Binance, Bybit and Hyperliquid using CoinMarketCap derivatives data.

Pick a holding period and fee type to see the strongest long and short pairing per asset. Carry shows the estimated net return. Farm shows what the same hedge would cost per million dollars of traded volume. Each row shows estimated capacity and how long the pair has stayed positive. The dashboard flags thin markets, unusual annualized rates and missing fees.

Carry Desk checks settlement periods against exchange feeds and saves observations locally in SQLite. A watcher can print opportunities or send Telegram alerts when return, size and persistence thresholds all pass. The Python standard library runs the whole application. A labelled demo works offline.

## Live observations

- **08 Dec 2026 at 02:25:51 IST.** The CLI ranked 45 pairs. 8 had a positive estimated return after fees.

- **08 Dec 2026 at 02:25:51 IST.** ALGO ranked first, long binance and short bybit, with an estimated 0.2718% return after fees and $61,210.60 capacity per leg.

The [SQLite extract](../evidence/submission-scan.json) contains the ranked rows, the scan command and the CoinMarketCap request timestamps. Match those timestamps to the [call log](../evidence/calls.log). The estimates use the observed funding spread and base fees.

## API use and evidence

| Endpoint | Why it matters |
|---|---|
| `/v5/exchange/derivatives/list` | Gets maker and taker fees for both sides of the hedge |
| `/v5/exchange/derivatives/market-pairs/list/latest` | Compares funding, USD open interest and turnover across venues |
| `/v5/cryptocurrency/derivatives/market-pairs/list/latest` | Checks matching contracts for an asset across exchanges |

The shared derivatives schema lets the same ranking compare a decentralized venue with centralized exchanges. Fees and USD liquidity fields make it possible to show the cost and potential size of each pair. [Representative responses](evidence-samples/) include the original trimmed data. The [call log](../evidence/calls.log) records credit use.

CMC supplied the funding rate without the settlement interval. [Calibration](FUNDING_CALIBRATION.md) matched quotes to exchange-native observations at nearby timestamps. The comparison supported using each contract’s own settlement period. Default rankings require a verified interval and exclude nonstandard periods. A funding-history endpoint would allow backtesting before a user starts collecting. Today `store.py` builds the history locally and breaks a streak after a long gap. Order-book depth would improve the capacity estimate.

## Draft X post

How long does a funding spread need to last to cover fees? Carry Desk compares perpetuals across Binance, Bybit and Hyperliquid, tracks positive streaks and flags thin markets using CoinMarketCap data. Built with Python’s standard library. #BuildwithCMC

## 90-second demo

For a keyless walkthrough, start the labelled demo dashboard before recording:

```sh
python3 -m carrydesk serve --demo
```

For a live walkthrough, open two terminals in the repo with `CMC_PRO_API_KEY` already set. Start the dashboard in the first terminal before recording.

```sh
python3 -m carrydesk serve
```

- **0–15 seconds.** Open [the dashboard](http://127.0.0.1:8000). Pick a row and point out the long and short venues. Explain that the estimate includes opening and closing both legs.
- **15–30 seconds.** Change the hold time, then switch between maker and taker. Show how fees change the net result. Point to the capacity estimate and any visible flags.
- **30–45 seconds.** Switch to Farm. Explain the cost per million dollars of traded volume. A negative cost means estimated funding covers the fees.
- **45–60 seconds.** In the second terminal, run `python3 -m carrydesk scan --top 5`. Compare breakeven hours with the intended hold. Mention the CLI’s liquidity floors.
- **60–75 seconds.** Run `python3 -m carrydesk watch --once --min-persist 1 --alert-net 0 --min-capacity 0`. Explain that a dry run prints qualifying pairs and can return an empty list.
- **75–90 seconds.** Run `head -n 10 docs/FUNDING_CALIBRATION.md`. Show a matched rate and interval, then return to the dashboard’s persistence column. Explain how local polls fill the history gap.
