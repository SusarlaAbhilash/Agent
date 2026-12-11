# NIFTY RSI Options Trading Platform

A full-stack algorithmic trading, historical 1m-to-5m aggregation, backtesting, manual verification, and trade-management platform exclusively for **NIFTY 50 Call Options Buying (CE only; PE is a filter only)**.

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
  1. CE RSI crosses from `prev_rsi <= 30` to `curr_rsi > 30`.
  2. NIFTY spot RSI on the same confirmed timestamp also crosses from `prev_rsi <= 30` to `curr_rsi > 30`.
  3. Current CE candle is green (`Close > Open`).
  4. PE RSI on the exact same confirmed candle timestamp is `<= 60` (missing/stale/unavailable or `> 60` blocks CE entry). PE never generates trades.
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
  - Missing 1m candles flag the 5m interval `is_complete = False` and exclude it from default strategy evaluation.
- Automatic post-aggregation validation (`DataValidationReport`) verifies every 5m bar against its 1m source and reports `PASS`/`FAIL`.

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
