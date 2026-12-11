# Incremental Historical Candle Uploads

The Historical Data page supports appending new Upstox NIFTY 1-minute candles to the existing dataset. It is designed for small date gaps (for example, 2–10 December 2026) and multi-year additions.

## Upload workflow

1. Open **Historical Data**.
2. In **Append More Historical Data**, optionally choose a start date and end date. Leave both blank to import all dates present in the selected files.
3. Select whether timestamps represent candle-start or candle-end time. Upstox candle timestamps should be checked against the export used; do not assume the convention.
4. Select one or more NIFTY spot and/or NIFTY CE/PE candle files.
5. Follow the import job in **Import & Aggregation Jobs** and review the validation report.
6. Open **Backtest**. Its built-in RSI date selector uses imported NIFTY spot sessions because that strategy requires spot RSI confirmation. The **Custom Pine Script Backtester** can also select option-only dates, so a single CE/PE script can be tested even when spot candles were not uploaded for that session.

## Accepted formats and required identity

CSV is recommended for large, multi-year datasets. CSV files are read in chunks of 100,000 rows. Excel and JSON are supported, but their parsers load the workbook/JSON payload into memory; convert very large exports to CSV where practical.

Candle fields include timestamp, open, high, low, close, volume and (when available) OI. Option rows must identify the exact contract with instrument_key, trading_symbol, strike_price, option_type (CE/PE), and expiry. Include lot_size and expiry_type or weekly where available. The importer does not infer an option contract from a missing key or from a generic NIFTY label.

Upstox JSON candle arrays do not by themselves identify which contract was downloaded. Add instrument_key and trading_symbol at the JSON root or inside meta; option JSON also needs strike, option type and expiry metadata. An unidentified JSON payload is rejected rather than being silently treated as NIFTY spot.

## Append and duplicate policy

- Uploaded source files are retained in DATA_DIR/uploads.
- The database's unique key is (instrument_key, timestamp).
- Existing one-minute candles are never overwritten by an upload. Existing keys are counted as duplicates; new keys are appended.
- An optional date range filters candle rows by their Asia/Kolkata trading date.
- The selected timestamp convention is recorded in the import job.
- Weekly/monthly expiry metadata is preserved when supplied. If the uploaded candles do not identify the expiry type and no manifest supplies it, the expiry is stored as unknown/unverified rather than guessed.
- After import, five-minute candles are rebuilt only for the affected dates and instruments, using all one-minute candles now stored for those scopes. This allows a later upload to fill missing minutes in an earlier five-minute interval.
- Validation reports record inserted, duplicate, rejected and invalid rows plus generated/complete/incomplete five-minute counts.

## Persistent storage and large uploads

In Docker Compose, ./data is mounted at /app/data, which is the backend's default DATA_DIR. The original uploaded files therefore survive container replacement as long as the host ./data directory is retained. When deploying outside Compose, set DATA_DIR to a persistent disk or mounted volume and keep adequate free space for the source files and database.

The production Nginx configuration proxies /api and /ws to the backend, permits request bodies up to 4 GB, disables request buffering for large uploads, and allows long-running upload/import requests. For multi-year uploads, prefer CSV and upload the spot/options files together when practical.

## Safety

Only NIFTY 50 spot and NIFTY CE/PE options are imported; futures and other index/stock derivatives remain excluded. Do not remove the DATA_DIR/uploads source files or database volume if you need to retain the original uploads. Import completion means the data was stored and aggregation/validation ran; it does not by itself prove TradingView RSI parity or that every selected date/expiry has sufficient contracts for a backtest.
