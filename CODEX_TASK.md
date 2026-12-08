You are continuing a hackathon project called Carry Desk in this repo. Read README.md and carrydesk/engine.py first.

GOAL
Ship a polished, working submission for "Build with CMC: API Hackathon Round 2" (Markets and Trading Tools track) by 2026-12-09 23:59 UTC. Judging: does it work (30), usefulness to a real person (25), interesting use of the CMC API (20), code quality and documentation (15), presentation (10).

WHAT EXISTS
Python 3.9+, stdlib only. `python3 -m carrydesk probe|scan|farm`. engine.py ranks the best (long venue, short venue) pair per coin by funding carry net of fees. Farm mode shows the USD cost per $1M of traded volume. cmc.py is a client that saves every real API call to evidence/. 9 unit tests pass. It has only been run on synthetic data (--demo) so far. PROBE_OUTPUT.txt holds the first live API output.

CMC ENDPOINTS (use only these)
- GET /v5/exchange/derivatives/list (fees, OI, volume per venue)
- GET /v5/exchange/derivatives/market-pairs/list/latest (per-venue perps: funding_rate, index_basis, open_interest, volume)
- GET /v5/cryptocurrency/derivatives/market-pairs/list/latest (one coin across venues)
Auth header X-CMC_PRO_API_KEY comes from env CMC_PRO_API_KEY. Data is latest-only and cached 60s upstream.

TASKS, in order. Commit after each.
1. Verify assumptions using PROBE_OUTPUT.txt: (a) funding interval per venue, i.e. whether CMC reports raw per-interval rates or normalised ones; (b) fee units, percent vs fraction; (c) whether open_interest and volume in quotes[] are USD. Fix engine.py, INTERVAL_H, parse_fees, tests and README to match. Do not guess. If the output is ambiguous, say exactly what you need.
2. Persistence tracking: add carrydesk/store.py using sqlite3 (history.db, gitignored) that records each poll's best spread per coin. Expose "positive for N consecutive polls" so users can tell a durable edge from a one-off spike. This substitutes for the missing funding-history endpoint.
3. `serve` command: stdlib http.server dashboard on localhost:8000. Single static HTML file, no CDN, works in light and dark mode. Mode toggle (carry/farm), hold-hours input, maker/taker toggle, 60s auto-refresh, last-updated time, a visible warning when a fee was assumed, and a persistence column. JSON at /api/opps. Cache upstream calls for 60s to save credits.
4. `watch` command: poll every 60s and send a Telegram message when net_over_hold >= --alert-net and capacity >= --min-capacity. Env TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID. Per-pair cooldown. `--dry-run` prints instead of sending.
5. Optional, only if 1-4 are done: a minimal MCP stdio server (carrydesk/mcp_server.py) exposing best_carry(coin, hold_hours) and cheapest_volume(hold_hours). Stdlib only: handle initialize, tools/list and tools/call.
6. Docs: update the README (architecture, how to run, limits, honest API feedback). Add docs/SUBMISSION.md with: the DoraHacks project description, endpoints used, where the evidence lives, "what the API made possible / where it got in the way" using real observations from tasks 1-3, the track, a draft X post with #BuildwithCMC, and a 90-second demo script.

RULES
- Never write or commit the API key. Before the final commit, grep the repo and evidence/ for it.
- Keep evidence/calls.log and curated docs/evidence-samples/ committed as proof of real calls. Per-call JSON stays local. Never fabricate API responses, except in the clearly labelled --demo fixture.
- Standard library only unless a dependency is clearly worth it; justify it in the README.
- Every new module gets tests. `python3 -m unittest discover -s tests` must pass before each commit.
- Keep the code simple and readable, since code quality is judged.
- If the CMC API behaves differently from these notes, change the code and record it in docs/SUBMISSION.md.
- If blocked, stop and tell me exactly what you need.
