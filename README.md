# NIFTY RSI Options Trading Platform

A full-stack algorithmic trading, historical 1m-to-5m aggregation, backtesting, manual verification, and trade-management platform exclusively for **NIFTY 50 Options Buying (CE & PE)**.

## Core Architecture

- **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, Pandas, NumPy, WebSockets.
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, TradingView Lightweight Charts.
- **Database**: PostgreSQL 16 (via Docker Compose / `DATABASE_URL`) with Alembic migrations, unique candle constraints, and indexed historical queries (local SQLite WAL fallback for development without Docker).
- **Cache / PubSub**: Redis 7 (with seamless in-memory fallback when `REDIS_URL` is unset).
- **Broker Integration**: Modular `BrokerAdapter` with `UpstoxBrokerAdapter` (active/expired historical candles, option chain, live orders, reconciliation) and `PaperBrokerAdapter` (default).

## Exact Strategy Rules (Deterministic, No AI, No Extra Indicators)

- **Scope**: NIFTY 50 CE & PE options buying only. Futures, equity cash, stock options, and short selling are strictly excluded.
- **Indicator**: `RSI(14)` using **Wilder's RMA** on candle closing prices, computed independently for NIFTY spot, selected CE, and selected PE, and independently for `1m` and generated `5m` candles.
- **Entry Condition**:
  1. The selected option leg (CE or PE) RSI crosses from `prev_rsi <= 30` to `curr_rsi > 30`.
  2. NIFTY spot RSI on the same confirmed timestamp also crosses from `prev_rsi <= 30` to `curr_rsi > 30`.
  3. The selected option candle is green (`Close > Open`).
  4. The opposite option RSI on the exact same confirmed timestamp is `<= 60` (missing/stale/unavailable or `> 60` blocks the entry).
- **Exit Condition**:
  - Own option RSI meets `prev_rsi < 60` and `curr_rsi >= 60` on the confirmed candle. Opposite option RSI never blocks an exit.
- **Execution Model**:
  - **Backtest**: Signals are confirmed at candle close; entry and exit fill at the next available candle open. A signal on the final available candle is not filled and is reported as unresolved/unfilled.
  - **Live/Paper**: Submits immediately upon candle confirmation and records actual fill price separately from signal candle close.

## One-Minute Source of Truth & Automatic 5-Minute Aggregation

- Only **1-minute** historical data is imported (`CSV`, `Excel`, `JSON`, Upstox API JSON). Original 1m records in `historical_candles` are never modified.
- `5-minute` candles are automatically generated in `Asia/Kolkata` aligned to the `09:15` regular session (`09:15–09:20`, `09:20–09:25`, ...) with:
  - `Open = first 1m Open`, `High = max(1m High)`, `Low = min(1m Low)`, `Close = last 1m Close`
  - `Volume = sum(1m Volume)`
  - `OI = last valid 1m OI snapshot` (never summed), `change_in_oi = last - first`
  - Missing 1m candles flag the 5m interval `is_complete = False`; incomplete intervals remain visible for diagnosis but are excluded from the 5m RSI input series and strategy signal evaluation.
- Automatic post-aggregation validation (`DataValidationReport`) verifies every 5m bar against its 1m source and reports `PASS`/`FAIL`.


## Repository Historical Dataset (One Year)

The repository includes the 1-minute NIFTY dataset report, spot candles, options candles, contract manifest, and daily ATM mapping under `historical_data/output_1m/`. The options file is stored with Git LFS (approximately 586 MB); the repository Git tree contains only its small pointer until the LFS object is downloaded.

After cloning the repository, run:

```bash
git lfs install
git lfs pull
```

Then start the application and open **Historical Data**. The **Repository Historical Dataset** panel displays the report's date coverage and file readiness. Choose **Import Full Repository Dataset** to import the spot/options candles with the manifest and daily ATM mapping. The report JSON, manifest CSV, and ATM mapping CSV are treated as metadata, not candle input. Futures CSV files are excluded.

The checked-in report describes **2025-11-26 through 2026-11-25**, with 247 days having options coverage, 4,080,650 option candles, 3,210 contracts with candles, and zero reported download failures. The app independently reports the coverage actually present in its database after import.

## Multi-Day Backtesting

Open **Backtest** and use **Backtest From / Backtest To** followed by **Run All Trading Days**. Each trading date resolves its own nearest historical expiry from the imported daily mapping, then tests all CE/PE strikes available for that date. The result lists closed and unresolved trades by date; charts are loaded on demand for an individual date to keep the one-year response smaller. Dates without a verified expiry or available option contracts are listed separately rather than silently skipped.

## Running Locally

### Backend
```bash
cd backend
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run build   # or npm run dev
```

### Docker Compose (PostgreSQL 16 + Redis 7 + FastAPI + Nginx)
```bash
cp .env.example .env
docker compose up --build -d
```

### Automated Tests
```bash
cd backend
python -m pytest -v
```
