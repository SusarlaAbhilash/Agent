# Historical Data, Charting & Backtest Audit

## Scope reviewed

Reviewed the repository's historical importer, 1m-to-5m aggregator and validator, RSI implementation, built-in backtest engine, strategy evaluator, live signal engine, historical/backtest API routes, React backtest page, chart component, data models, test suite, and the committed historical downloader run summary.

## Confirmed findings and repairs

1. **Git LFS pointer mistaken for CSV data** — the large options CSV in the repository is an LFS pointer (the pointer reports a 586,218,742-byte object). The importer now detects pointer files during inspection and import and stops with instructions to run `git lfs pull` or upload the materialized CSV. This prevents a false-success/empty import.
2. **Historical coverage was not visible** — added an API and Backtest-page coverage panel reporting the actual imported NIFTY 50 trading-day count, date span, and 1m candle count from the connected database.
3. **Only one day could be backtested per request** — added date-range backtesting. It enumerates NIFTY spot sessions in the selected date range, resolves the nearest expiry separately for each date, uses that day's available strikes, reports skipped dates, persists each daily run, and returns compact per-day trade reports. Charts are fetched only when a specific day is opened, avoiding a huge multi-month chart response.
4. **Same-close fills caused optimistic results** — historical backtests now confirm signals at candle close and execute at the next available candle open. Signal and fill timestamps/prices are retained separately. Final-candle signals without a following executable bar are explicitly unresolved/unfilled and are not persisted as executed trades.
5. **CE/PE execution and filtering** — both CE and PE can independently open long-option positions in the built-in historical backtest and live signal engine. Each leg requires its own RSI recovery and green candle, the NIFTY spot RSI recovery on the exact same confirmed timestamp, and the opposite option RSI <=60 at that timestamp. Missing/stale opposite-option RSI blocks entry. Exits are evaluated on the held leg's own RSI; opposite-option and NIFTY filters do not block exits.
6. **NIFTY confirmation** — both historical and live CE/PE entries require NIFTY spot RSI to recover from <=30 to >30 on the same timestamp as the option signal. The audit report previously described CE-only execution; that statement was stale and has been corrected to match the inspected engine and regression tests.
7. **No-trade explanations** — corrected the built-in backtest so a missing opposite-option filter identifies the correct leg (CE entries require PE RSI; PE entries require CE RSI), and NIFTY-recovery explanations identify the selected option leg. Added regression coverage for both CE and PE.
8. **Unrelated NSE_FO instruments could pass the import filter** — the importer and historical selectors now scope option records to the NIFTY symbol family and exclude BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX, BANKEX, and stock options.
9. **Chart rendering lifecycle** — chart containers now have explicit heights; candle series are sorted and deduplicated by epoch before calling Lightweight Charts; chart callbacks/maps use refs so live candle updates do not destroy and recreate chart instances; markers show actual next-bar execution prices.
10. **Live replay RSI warm-up** — the replay runtime now loads all prior-session 1m candles for NIFTY and the selected CE/PE instruments before replay begins. The incremental Wilder calculators therefore continue across sessions, and the 5m RSI is prebuilt from complete 1m buckets. Starting a new replay clears stale in-memory series first.
11. **Cumulative capital safety** — `max_daily_capital` now counts both open-position capital and the entry capital of trades already closed today; it no longer resets available daily capital when a position closes. The risk gate also rejects zero, negative, NaN, and infinite reference prices before sizing.
12. **Automated verification** — added regression tests for LFS pointers and NIFTY-only filtering, next-open execution, NIFTY RSI entry filtering, CE/PE live signals, no-trade explanations, Pine execution semantics, historical live-RSI warm-up, cumulative daily capital, invalid reference prices, and broker-mode mismatch protection. Latest verified code commit `c941f776d073a73103dc591e738906233da08883` passed Ruff core lint checks, Alembic migrations, backend pytest (43 passed), strict npm audit (0 vulnerabilities), and frontend TypeScript/Vite build.
14. **Broker-mode safety** — the execution engine now fails closed if the configured PAPER/LIVE mode does not match the adapter actually attached to it. Entry orders are rejected before an order is created; exits and reconciliation are blocked rather than routing a position through the wrong broker. A regression test covers the mismatch and the correctly named Upstox adapter test double. This guard does not implement live Upstox stream wiring; the limitation below remains.
13. **CI enforcement** — CI now runs `ruff check . --select E4,E7,E9,F` and fails if `npm audit` reports dependency vulnerabilities; the previous audit step swallowed npm audit's nonzero exit code.

## Historical data evidence in repository

The committed `historical_data/output_1m/run_summary 1 min.json` reports:
- Requested period: 2025-11-26 through 2026-11-25
- NIFTY spot: 92,320 1m candles across 247 trading days
- Option coverage: 247/247 spot trading days
- Options: 4,080,650 candles across 3,210 contracts
- Reported download failures: 0

The committed contract manifest was independently parsed: 3,210 unique contract rows, 1,605 CE and 1,605 PE, all marked `ok`; the daily ATM mapping has 247 rows, all marked `ok`, with 42 expected/found contracts per trading day. The manifest records both 65- and 75-unit lot sizes, so historical sizing must use each contract's recorded lot size rather than applying one current lot size to the whole year.

The summary also records a three-day recent-refetch setting. That setting is a downloader refresh window, not the total historical dataset length.

- **Futures summary discrepancy:** the futures CSV was inspected separately and contains 92,320 rows across 13 instrument keys; the run-summary JSON reports 93,110 futures candles. This 790-row difference is unresolved. The original CSV and summary were left unchanged, and futures are excluded from NIFTY options import/backtesting.

## Important validation limits

- The actual 586 MB options CSV object is not present in GitHub's ordinary file content; only its Git LFS pointer is available. The live database and deployment environment are not accessible through repository access, so its current imported row counts and live chart behavior cannot be directly observed from this audit.
- **Live Upstox feed/order path is not implemented end-to-end:** `LivePlatformRuntime` constructs `ExecutionEngine` with `PaperBrokerAdapter`; its `get_active_broker()` selector is not called anywhere. The API exposes `/api/live/start-replay` and `/api/live/stop`, but no live-start endpoint or `MarketDataStreamerV3` feed integration exists. The Upstox adapter has REST market-data/order methods, but this alone does not create the live tick-to-candle-to-signal path. Therefore real-time Upstox charts and real live order execution are **not verified and are currently unavailable through the runtime**. Do not enable live trading or infer it is working from the settings toggle; implement and sandbox-test the feed/broker wiring first.
- Historical RSI warm-up is now covered for replay using prior-session database candles. A true Upstox live feed is still absent, so this does not validate a real-time feed's data continuity.
- The new coverage panel/API is the authoritative check after deployment. If it reports only three trading days, materialize/upload the complete dataset and run a full-range import.
- The current audit branch has a draft PR; no changes have been merged to `main`. The 274 CI runs inspected through run #274 include 82 failed runs across 50 distinct failing commits (push/PR duplicates account for repeated runs). Their logs showed transient implementation failures during the iterative repair cycle: stale frontend lockfile, TypeScript model/API mismatches, missing Python imports/arguments, a live event payload assertion mismatch, and Pine trailing-stop fill/reason mismatches. These failure signatures are cleared by the latest passing commit; the current commit must remain the one validated by CI.
- The multi-day runner creates and persists one BacktestRun per trading day. Very large ranges with every available strike can still be computationally intensive; range mode skips visual overlay calculations and returns compact summaries, while full charts are loaded per day on demand.
- Live broker execution timing remains broker-dependent. Historical next-bar-open fills are a deterministic backtest assumption and are not a promise of actual live fills.

## Current CI status

- Latest push CI: [run 48881191981 (#273)](https://github.com/SusarlaAbhilash/Agent/actions/runs/48881191981) — PASS on code commit `c941f776d073a73103dc591e738906233da08883`.
- Latest pull-request CI: [run 48881200271 (#274)](https://github.com/SusarlaAbhilash/Agent/actions/runs/48881200271) — PASS on the same code commit.
- Backend: `ruff check . --select E4,E7,E9,F` passed; all three Alembic upgrades passed; pytest **43 passed** (2 dependency deprecation warnings).
- Frontend: lockfile synchronization, `npm ci`, npm audit (**0 vulnerabilities**), and TypeScript/Vite production build passed.
- The two successful runs cover the same code SHA. They were triggered by the audit-branch push and PR update; no merge or deployment was performed.
- The branch also defines `Refresh Frontend Lock`; no separate run for that workflow was returned in the inspected run history. The main CI workflow performs lockfile synchronization and clean installation directly.

## Deploy / verify

1. Fetch the audit branch or merge the pull request after CI passes.
2. Materialize the large source dataset locally with `git lfs install` and `git lfs pull`, or upload the full CSV in Historical Data.
3. Import the full date range without start/end date restrictions.
4. Open Backtest and confirm the coverage panel shows the expected trading-day span.
5. Run a date-range backtest, inspect skipped dates, then load individual day charts and compare signal/fill timestamps with the source candles and TradingView RSI.
