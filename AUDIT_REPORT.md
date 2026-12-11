# Historical Data, Charting & Backtest Audit

## Scope reviewed

Reviewed the repository's historical importer, 1m-to-5m aggregator and validator, RSI implementation, built-in backtest engine, strategy evaluator, live signal engine, historical/backtest API routes, React backtest page, chart component, data models, test suite, and the committed historical downloader run summary.

## Confirmed findings and repairs

1. **Git LFS pointer mistaken for CSV data** — the large options CSV in the repository is an LFS pointer (the pointer reports a 586,218,742-byte object). The importer now detects pointer files during inspection and import and stops with instructions to run `git lfs pull` or upload the materialized CSV. This prevents a false-success/empty import.
2. **Historical coverage was not visible** — added an API and Backtest-page coverage panel reporting the actual imported NIFTY 50 trading-day count, date span, and 1m candle count from the connected database.
3. **Only one day could be backtested per request** — added date-range backtesting. It enumerates NIFTY spot sessions in the selected date range, resolves the nearest expiry separately for each date, uses that day's available strikes, reports skipped dates, persists each daily run, and returns compact per-day trade reports. Charts are fetched only when a specific day is opened, avoiding a huge multi-month chart response.
4. **Same-close fills caused optimistic results** — historical backtests now confirm signals at candle close and execute at the next available candle open. Signal and fill timestamps/prices are retained separately. Final-candle signals without a following executable bar are explicitly unresolved/unfilled and are not persisted as executed trades.
5. **PE trades were incorrectly possible** — built-in backtest and live signal evaluation now execute CE only. PE remains a timestamp-aligned RSI filter and chart; PE never opens a position.
6. **NIFTY confirmation was missing from historical CE entry evaluation** — backtest entry now requires both NIFTY spot RSI and CE RSI to recover from <=30 to >30 on the same confirmed timestamp, a green CE candle, and PE RSI <=60 at that timestamp. Missing/stale PE data blocks the entry.
7. **Unrelated NSE_FO instruments could pass the import filter** — the importer and historical selectors now scope option records to the NIFTY symbol family and exclude BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX, BANKEX, and stock options.
8. **Chart rendering lifecycle** — chart containers now have explicit heights; candle series are sorted and deduplicated by epoch before calling Lightweight Charts; chart callbacks/maps use refs so live candle updates do not destroy and recreate chart instances; markers show actual next-bar execution prices.
9. **Automated verification** — added regression tests for LFS pointers and NIFTY-only filtering, updated next-open execution assertions, added NIFTY RSI entry-filter tests, and introduced backend pytest + frontend TypeScript/Vite CI.

## Historical data evidence in repository

The committed `historical_data/output_1m/run_summary 1 min.json` reports:
- Requested period: 2025-11-26 through 2026-11-25
- NIFTY spot: 92,320 1m candles across 247 trading days
- Option coverage: 247/247 spot trading days
- Options: 4,080,650 candles across 3,210 contracts
- Reported download failures: 0

The summary also records a three-day recent-refetch setting. That setting is a downloader refresh window, not the total historical dataset length.

## Important validation limits

- The actual 586 MB options CSV object is not present in GitHub's ordinary file content; only its Git LFS pointer is available. The live database and deployment environment are not accessible through repository access, so its current imported row counts and live chart behavior cannot be directly observed from this audit.
- The new coverage panel/API is the authoritative check after deployment. If it reports only three trading days, materialize/upload the complete dataset and run a full-range import.
- A complete CI run is required before merging. The current audit branch has a draft PR; no changes have been merged to main.
- The multi-day runner creates and persists one BacktestRun per trading day. Very large ranges with every available strike can still be computationally intensive; range mode skips visual overlay calculations and returns compact summaries, while full charts are loaded per day on demand.
- Live broker execution timing remains broker-dependent. Historical next-bar-open fills are a deterministic backtest assumption and are not a promise of actual live fills.

## Deploy / verify

1. Fetch the audit branch or merge the pull request after CI passes.
2. Materialize the large source dataset locally with `git lfs install` and `git lfs pull`, or upload the full CSV in Historical Data.
3. Import the full date range without start/end date restrictions.
4. Open Backtest and confirm the coverage panel shows the expected trading-day span.
5. Run a date-range backtest, inspect skipped dates, then load individual day charts and compare signal/fill timestamps with the source candles and TradingView RSI.
