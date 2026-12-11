# NIFTY RSI Options Trading Platform — Complete Project Documentation

## 1. Overview & Trading Scope

The **NIFTY RSI Options Trading Platform** is a deterministic, full-stack algorithmic trading, historical backtesting, manual chart verification, and custom Pine Script testing platform built exclusively for **NIFTY 50 Call Options Buying (`CE` only; `PE` is a filter only)**.

### Enforced Trading Scope
- **Allowed Underlying**: `NIFTY 50` (`NSE_INDEX|Nifty 50`)
- **Allowed Instruments**: `NIFTY CE` options for execution; `NIFTY PE` is read-only confirmation/filter data and never opens a position (`NSE_FO|...`)
- **Trading Style**: Options buying only (long CE calls; PE is filter-only)
- **Strictly Excluded**: NIFTY futures (`NIFTY FUT`), stock futures, stock options, equity cash trading, and short selling (`strategy.short` when flat is rejected in both live/paper execution and the custom Pine sandbox)
- **Default Execution Mode**: Paper Trading (`paper_trading = True`, `live_trading_enabled = False`). Live trading requires explicit user enablement in Settings.
- **No External AI Dependencies**: All signal, aggregation, indicator, and Pine Script calculations run deterministically without AI API calls.

---

## 2. Technology Stack

### Backend (`backend/`)
- **Python 3.12** (`FastAPI 0.162.0`, `Pydantic 2.14.1`, `Uvicorn 0.54.0`, `WebSockets 17.3`)
- **Data & Math**: `Pandas 3.1.1`, `NumPy 2.5.4`, `OpenPyXL 3.1.5`
- **Database & Migrations**: `SQLAlchemy 2.1.6`, `Alembic 1.20.1`, `psycopg2-binary 2.9.13`
- **HTTP & Caching**: `HTTPX 0.28.1`, `Redis 8.2.0` (with automatic in-memory fallback when `REDIS_URL` is unset)
- **Testing & Linting**: `Pytest 9.1.1`, `Ruff 0.17.6`

### Frontend (`frontend/`)
- **React 18.3**, **TypeScript 5.6**, **Vite 5.4**, **Tailwind CSS 3.4**
- **Charting**: **TradingView Lightweight Charts (`lightweight-charts 4.2.1`)**
- **Icons**: `lucide-react`

### Infrastructure
- **PostgreSQL 16** + **Redis 7** + **Nginx** via [docker-compose.yml](file:///c:/Users/susar/OneDrive/Desktop/PSNL/Agent/docker-compose.yml)
- **Local Development Fallback**: SQLite with WAL mode (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`) in `backend/data/nifty_rsi.db` and in-memory cache when Docker/PostgreSQL/Redis are not running locally.

---

## 3. Implementation Phases Completed

| Phase | Scope | Key Modules |
|---|---|---|
| **Phase 1: Foundation** | Config, structured JSON logging, Redis/memory cache, SQLAlchemy 2.x ORM, Alembic migrations, Docker & Compose, Vite + React + Tailwind setup | `backend/app/config.py`, `logging_config.py`, `cache/redis_client.py`, `db/base.py`, `db/models.py`, `db/session.py`, `alembic/` |
| **Phase 2: Historical 1m Data** | Multi-format 1m importer (`CSV`, `Excel`, `JSON`, Upstox API JSON), file inspection, futures exclusion, `contract_manifest` & `daily_atm_mapping` ingestion | `backend/app/data_pipeline/importer.py` |
| **Phase 3: Automatic 5m Aggregation** | Session-aligned (`09:15` IST) `1m -> 5m` OHLCV + OI snapshot aggregator, missing-candle detection, post-aggregation self-validation (`PASS`/`FAIL`) | `backend/app/data_pipeline/aggregator.py`, `validator.py` |
| **Phase 4: TradingView-Compatible RSI** | Shared Wilder's RMA `RSI(14)` batch & incremental calculators + TradingView `ta.rsi(close, 14)` parity validator | `backend/app/indicators/rsi.py`, `rsi_parity.py` |
| **Phase 5: S/R Visual Overlays** | ChartPrime High Volume Boxes (`MPL 2.0`) & LuxAlgo S/R Levels with Breaks (`CC BY-NC-SA 4.0`), separate pivot vs confirmation times, persisted per-chart ON/OFF toggles | `backend/app/indicators/chartprime.py`, `luxalgo.py` |
| **Phase 6: Built-In Backtest Engine** | Exact strategy rules, verified historical expiry/contract mapping, `1m` / `5m` / `both` execution, no-look-ahead warm-up, manual verification fields, stats, CSV export | `backend/app/strategy/rsi_strategy.py`, `backend/app/backtest/engine.py` |
| **Phase 7: Custom Pine Script Backtester** | Safe Pine v4/v5/v6 lexer/parser/AST validator, sandboxed bar-by-bar interpreter (`indicator()` & `strategy()`), single-instrument (`NIFTY`/`CE`/`PE`) runner, DB history, CSV export | `backend/app/pine_engine/parser.py`, `runtime.py`, `backtester.py` |
| **Phase 8: Live Data & Strike Selection** | Upstox v2/v3 adapters (active/expired candles, option chain), automatic CE/PE selector (₹130 min / ₹135 preferred, locked while open), live 1m/5m signal engine, WebSocket stream | `backend/app/brokers/upstox.py`, `live/strike_selector.py`, `live/signal_engine.py`, `live/runtime.py` |
| **Phase 9: Execution, Risk & UI** | Paper broker adapter, idempotency deduplication, partial/full/rejected/cancelled orders, retries, reconciliation, kill switch, 9-tab React + Lightweight Charts terminal | `backend/app/brokers/paper.py`, `live/execution_engine.py`, `main.py`, `frontend/src/` |
| **Phase 10: Verification** | 17 automated pytest tests, frontend TypeScript/Vite build, real CSV 1m import + 5m validation + all-strike backtest + Pine backtest verification | `backend/tests/*` |

---

## 4. How Each Functionality Works

### 4.1 Historical 1-Minute Data Ingestion (`backend/app/data_pipeline/importer.py`)
1. **File Inspection (`inspect_historical_file`)**: Reads sample rows and columns, detects timestamp convention (`candle_start` vs `candle_end`), and returns schema preview before import.
2. **Strict Filtering & Preservation**:
   - Rejects any instrument containing `FUT` or `EQ` (`_is_excluded_instrument`) and logs `records_rejected`.
   - Normalizes timestamps to `Asia/Kolkata` (`IST`), validates regular NIFTY session bounds (`09:15:00` to `15:29:00`), and verifies OHLC integrity (`open, high, low, close > 0`, `high >= max(open, close)`, `low <= min(open, close)`).
   - Inserts into `historical_candles` using conflict-ignoring batch upserts on `(instrument_key, timestamp)` so original 1m records are **never overwritten** when 5m candles are generated.
   - Imports `contract_manifest` and `daily_atm_mapping` CSVs into `instruments`, `historical_expiries`, and `daily_atm_mappings` for exact historical contract resolution.
3. **Background Execution**: Large imports (e.g., 1-year `NIFTY_options_ATM10_1m.csv`) run in background threads/tasks (`DataImportJob`) without blocking live execution or API responsiveness.

### 4.2 Automatic 1-Minute to 5-Minute Aggregation & Validation (`aggregator.py`, `validator.py`)
1. **Alignment (`normalize_to_5m_bucket_start`)**: Floors `Asia/Kolkata` timestamps to 5-minute intervals beginning at `09:15` (`09:15–09:19` -> `09:15`, `09:20–09:24` -> `09:20`, ..., `15:25–15:29` -> `15:25`).
2. **Isolation**: Groups strictly by `(instrument_key, trading_date, expiry, strike_price, option_type, bucket_epoch)`. Never aggregates across overnight gaps, different dates, different expiries, or CE/PE legs.
3. **OHLCV & OI Snapshot Rules**:
   - `Open = first 1m open`, `High = max(1m high)`, `Low = min(1m low)`, `Close = last 1m close`
   - `Volume = sum(1m volume)`
   - `OI = last valid 1m OI observation` (never summed); `change_in_oi = last_valid_oi - first_valid_oi`
4. **Missing-Candle Protection**: Checks whether all 5 distinct 1-minute slots (`bucket_epoch + 0, 60, 120, 180, 240`) exist. If any are missing, `is_complete = False` and `incomplete_reason` lists the exact missing timestamps. Synthetic candles are **never** fabricated, and incomplete 5m intervals are excluded from strategy signal evaluation by default.
5. **Automatic Validation (`validate_5m_aggregation`)**: Recomputes expected 5m OHLCV/OI/counts directly from `historical_candles`, checks for duplicates, OHLC consistency, cross-session/cross-expiry contamination, and runs a Wilder RSI self-check, saving a `DataValidationReport` (`PASS` or `FAIL` with exact date/instrument failures).

### 4.3 TradingView-Compatible RSI(14) & Parity Validator (`rsi.py`, `rsi_parity.py`)
- **Formula**: Exact Wilder's RMA (`ta.rma` with `length = 14`) on closing prices:
  - `change = close[i] - close[i-1]`
  - `gain = max(change, 0)`, `loss = max(-change, 0)`
  - First valid `avg_gain` / `avg_loss` at index `14` (15th candle) = SMA of first 14 diffs.
  - Subsequent bars: `rma = (prev_rma * 13 + current) / 14`.
  - `RSI = 100 - (100 / (1 + avg_gain / avg_loss))` (with zero-loss = `100.0`, zero-gain = `0.0`, flat both-zero = `50.0`).
- **Continuity**: Warm-up history is loaded chronologically (`trading_date <= trade_date`, never resetting at each session open) per unique `instrument_key`. Full `float64` precision is preserved before comparing against `30.0` and `60.0`.
- **Parity Validator (`validate_tradingview_rsi_parity`)**: Compares application `RSI(14)` against TradingView `ta.rsi(close, 14)` bar-by-bar, verifying first valid index (`14`), exact `30` and `60` crossings, overnight gap continuity, and max difference (`PASS`/`FAIL`).

### 4.4 Built-In RSI Strategy & Execution Model (`rsi_strategy.py`, `backtest/engine.py`)
- **Entry Condition** (evaluated on confirmed candles; `is_complete=True`):
  1. CE RSI crosses from `prev_rsi <= 30.0` to `curr_rsi > 30.0`.
  2. NIFTY spot RSI at the same confirmed timestamp also crosses from `prev_rsi <= 30.0` to `curr_rsi > 30.0`.
  3. The CE candle is green (`Close > Open`).
  4. PE RSI at the **exact same timestamp** has `RSI <= 60.0`. If PE RSI is `> 60.0` or `None` (missing/stale), the CE entry is **blocked** and the exact reason is recorded.
  5. PE is never traded. Only CE positions are created; PE candles remain visible for manual confirmation.
- **Exit Condition** (CE only; PE RSI never blocks an exit):
  - `prev_rsi < 60.0` and `curr_rsi >= 60.0` -> exit at the next available candle open.
- **Price Model**:
  - **Backtest**: Signals are confirmed at candle close and executed at the next available candle's `open`, avoiding same-close look-ahead. A final-candle signal without a following bar is explicitly marked unfilled; open positions without an exit fill remain unresolved. Signal timestamps/prices and execution timestamps/prices are stored separately.
  - **Live/Paper**: Signals trigger order submission immediately after candle confirmation; actual broker fill price (`fill_price`), timestamps (`submitted_at`, `broker_ack_at`, `executed_at`), and charges are stored separately from `signal_candle_timestamp` and `signal_candle_close`.
- **Both-Timeframe Ordering**: Selecting `both` always renders **Section A: One-Minute Backtest** first and **Section B: Five-Minute Backtest** (using auto-generated 5m candles) second, with completely independent RSI, signals, trades, and summary metrics.
- **No-Trade Reporting**: Strikes with 0 trades display `"No trade generated for this strike on this date."` with the exact determinable reason (e.g., `"RSI never crossed above 30"`, `"Opposite-option RSI was above 60"`, `"Historical instrument mapping was not verified"`).

### 4.5 Visual Overlays: ChartPrime & LuxAlgo (`chartprime.py`, `luxalgo.py`)
Both indicators are **visual overlays only** and never alter RSI values or built-in strategy decisions:
1. **ChartPrime — Support and Resistance (High Volume Boxes) (`MPL 2.0`)**:
   - Signed volume with persistent `isBuyVolume` across dojis (`Close == Open`).
   - `vol_hi = highest(Vol / 2.5, vol_len)` and `vol_lo = lowest(Vol / 2.5, vol_len)`.
   - `pivothigh(close, lookback, lookback)`, `pivotlow(close, lookback, lookback)`, and `ATR(200) * box_width`.
   - Creates green support boxes (`pivotLow` & `Vol > vol_hi`) and red resistance boxes (`pivotHigh` & `Vol < vol_lo`), dynamically extends right edge, switches solid/dashed borders & colors on breakout/hold (`crossover`/`crossunder`), and emits `◆`, `Break Sup`, and `Break Res` markers.
   - Records `pivot_timestamp` separately from `confirm_timestamp`.
2. **LuxAlgo — Support and Resistance Levels with Breaks (`CC BY-NC-SA 4.0`)**:
   - Preserves `fixnan(pivothigh(leftBars, rightBars)[1])` and `fixnan(pivotlow(leftBars, rightBars)[1])`.
   - Plots red resistance (`#FF0000`) and blue support (`#233dee`) segments with visual offset `-(rightBars + 1)` while storing actual `confirm_timestamp` separately.
   - Computes `EMA(volume, 5)`, `EMA(volume, 10)`, and `osc = 100 * (short - long) / long`.
   - Emits `B` (Bullish/Bearish Break when `osc > volumeThresh`), `Bull Wick`, `Bear Wick` markers, and break alert events.
3. **Independent Toggles**: Each chart (`NIFTY`, `CE`, `PE` in both Live Dashboard and Backtest) has independent `ChartPrime: ON/OFF` and `LuxAlgo: ON/OFF` toggles plus `Apply to All` controls, persisted in `indicator_settings.toggles_json`.

### 4.6 Chart Synchronization & Manual Verification (`ChartSyncContext.ts`, `CandleRsiChartPanel.tsx`)
- **Timestamp-Based Synchronization (`Sync Charts: ON/OFF`)**: Synchronizes visible time range (`{ from, to }` in Unix epoch seconds—never array indices) and crosshair position across NIFTY, CE, and PE panels, guarded by an `isSyncing` lock to prevent feedback loops while preserving independent price scales.
- **Manual Crosshair Verification**: Hovering over any candle updates a verification bar displaying exact timestamp, OHLC, volume, OI, candle color, previous & current RSI, opposite-option RSI, ChartPrime support/resistance/delta-volume, LuxAlgo support/resistance/volume oscillator, and whether entry/exit rules were satisfied or blocked.

### 4.7 Custom Pine Script Backtester (`backend/app/pine_engine/`)
1. **Safe Parser & Compiler (`parser.py`)**:
   - Supports Pine Script `//@version=4`, `//@version=5`, and `//@version=6` (`indicator()`, `study()`, `strategy()`).
   - Never uses Python `eval` or `exec`. Tokenizes and parses into a typed AST, reporting exact `line` & `column` syntax errors and diagnostics for unsupported functions (e.g., `request.security`) or negative look-ahead indexing (`close[-1]`).
2. **Sandboxed Runtime (`runtime.py`)**:
   - Enforces max script size (`64 KB`), max bars (`200,000`), and CPU budget (`5.0s`).
   - Supports `var` persistent state across sessions, series indexing `[n]`, `input.*()`, `ta.*` (`rsi`, `sma`, `ema`, `rma`, `crossover`, `crossunder`, `highest`, `lowest`, `atr`, `tr`, `change`, `barssince`, `valuewhen`, `stdev`), `math.*`, `nz`, `na`, `fixnan`, `iff`, `plot`, `plotshape`, `plotchar`, `alertcondition`, and `strategy.*` (`entry`, `close`, `close_all`, `exit`).
   - **Indicator vs Strategy Handling**:
     - `strategy()` executes `strategy.entry/close/exit` with `tradingview_default` (`next_bar_open`, or close when `process_orders_on_close=true`) or `signal_candle_close`, commission, slippage, and pyramiding.
     - `indicator()` plots visual series/markers and allows mapping detected signal outputs to entry/exit triggers (or displays a clear explanation without inventing trades if unmapped).
3. **Single-Instrument Isolation (`backtester.py`)**:
   - Allows testing on **one** selected chart: `NIFTY Spot`, a single `CE (expiry, strike)`, or a single `PE (expiry, strike)` across `1m`, `5m`, or `both` (`1m` first, `5m` second).
   - Never alters the built-in RSI strategy or accesses broker credentials/live orders.

### 4.8 Live Signal Engine, Strike Selector, Execution & Risk (`backend/app/live/`, `brokers/`)
- **Automatic Strike Selector (`strike_selector.py`)**: Configurable `min_acceptable_premium` (`₹130`) and `preferred_replacement_premium` (`₹135`). Locks the selected CE/PE contract whenever a position is open in it, avoids unnecessary switching while `>= ₹130`, and replaces when flat and `< ₹130`.
- **Upstox & Paper Brokers (`upstox.py`, `paper.py`)**: Modular `BrokerAdapter` supporting Upstox v2/v3 active & expired historical candles, expired expiries/contracts, option chain, order placement, order status, and position reconciliation. Paper broker simulates full fills, partial fills, rejections, cancellations, and transient retries.
- **Execution & Risk (`execution_engine.py`)**: Master kill switch, explicit live-trading gate, `max_open_positions`, `max_capital_per_trade`, `max_daily_capital`, `max_daily_loss`, `idempotency_key` duplicate-order prevention, and `reconcile_positions()`.

---

## 5. Database Schema (30 Tables)

Defined in [models.py](file:///c:/Users/susar/OneDrive/Desktop/PSNL/Agent/backend/app/db/models.py) and managed via Alembic migrations (`c4abcc27e3f0` & `1eab7afac8e9`):
- **Market Data & Mapping**: `instruments`, `historical_expiries`, `daily_atm_mappings`, `historical_candles` (1m truth), `candles_5m` (generated 5m), `live_candles`, `rsi_cache`
- **Indicators & Settings**: `chartprime_events`, `luxalgo_events`, `indicator_settings`, `strategy_configurations`, `strategy_versions`, `application_settings`
- **Custom Pine Backtester**: `custom_pine_scripts`, `custom_script_versions`, `custom_script_inputs`, `custom_script_runs`, `custom_script_diagnostics`, `custom_script_trades`
- **Trading & Execution**: `signals`, `orders`, `order_events`, `open_positions`, `closed_trades`
- **Backtest & Pipeline Jobs**: `backtest_runs`, `backtest_results`, `data_import_jobs`, `aggregation_jobs`, `data_validation_reports`, `audit_logs`

---

## 6. REST & WebSocket API Endpoints

- **Health & Live**: `GET /api/health`, `GET /api/live/dashboard`, `GET /api/live/option-chain`, `POST /api/live/start-replay`, `POST /api/live/stop`, `WS /ws/live`
- **Positions & Orders**: `GET /api/positions/open`, `GET /api/positions/closed`, `POST /api/positions/{trade_id}/close`, `POST /api/positions/reconcile`, `GET /api/orders`, `GET /api/signals`
- **Historical Data & Validation**: `POST /api/historical/inspect`, `POST /api/historical/import`, `POST /api/historical/upload`, `GET /api/historical/jobs`, `GET /api/historical/validation-reports`, `GET /api/historical/readiness`, `GET /api/historical/dates`, `GET /api/historical/expiries`, `GET /api/historical/strikes`
- **Built-In Backtest**: `POST /api/backtest/run`, `POST /api/backtest/export-csv`, `GET /api/backtest/runs`
- **Indicators & RSI Parity**: `GET /api/indicators/settings`, `PUT /api/indicators/settings`, `POST /api/rsi/parity-validate`
- **Custom Pine Script Backtester**: `GET /api/pine/compatibility`, `POST /api/pine/compile`, `GET /api/pine/scripts`, `POST /api/pine/scripts`, `POST /api/pine/backtest`, `POST /api/pine/export-csv`, `GET /api/pine/runs`
- **Settings & Logs**: `GET /api/settings`, `PUT /api/settings`, `POST /api/settings/kill-switch`, `GET /api/logs`

---

## 7. Frontend User Interface (9 Navigation Tabs)

1. **Dashboard**: 3 side-by-side Live Charts (`NIFTY 50`, `Selected CE`, `Selected PE`) with candlesticks, ChartPrime/LuxAlgo overlays + independent ON/OFF toggles, RSI(14) underneath, `1m`/`5m` selector, `Sync Charts ON/OFF`, Paper Replay streamer, and Open/Closed Positions below.
2. **Option Chain**: Strikes, CE/PE LTP, Volume, OI, Change in OI (`—` for unavailable), Expiry, and selected CE/PE indicators.
3. **Positions**: Open Positions (with Manual Close & Broker Reconciliation), Closed Positions, Order Execution Ledger, and Live Signal Decisions.
4. **Backtest**: Date, Historical Expiry, multi-select CE/PE strikes (or All Strikes), `1m`/`5m`/`Both` (`1m` first, `5m` second), Data Readiness bar, 3 Candlestick+RSI+Overlay charts, Manual Crosshair Verification inspector, Summary Stats, No-Trade Reports, Trade Table with filters, and CSV export.
5. **Custom Pine Script Backtester**: Pine v4/v5/v6 editor, `.pine`/`.txt` upload, Saved Scripts, Compile/Validate with `line:col` diagnostics, Compatibility list, single-instrument selector (`NIFTY Spot`, `CE`, or `PE`), dynamic inputs, `indicator()` signal mapper, single-chart visual verification, 25-field trade table, `NO TRADE` banner, CSV export, and run history.
6. **Historical Data**: File inspector, 1m CSV/Excel/JSON + manifest/mapping importer, background job tracker, and Automatic Data & 5m Aggregation Validation Reports (`PASS`/`FAIL`).
7. **Strategy Settings**: Paper/Live mode, Master Kill Switch, strike selector premiums (`₹130`/`₹135`), lot size, capital & loss limits, brokerage.
8. **Indicator Settings**: ChartPrime & LuxAlgo parameters, persisted per-chart toggle matrix, MPL 2.0 & CC BY-NC-SA 4.0 notices, and **TradingView RSI(14) Parity Validator**.
9. **System Logs**: Database audit logs and live runtime structured logs.

---

## 8. Running, Testing & Verification

### Start Locally
```powershell
cd "c:\Users\susar\OneDrive\Desktop\PSNL\Agent\backend"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open: `http://127.0.0.1:8000`

### Build Frontend (after frontend edits)
```powershell
cd "c:\Users\susar\OneDrive\Desktop\PSNL\Agent\frontend"
npm run build
```

### Run Automated Tests
```powershell
cd "c:\Users\susar\OneDrive\Desktop\PSNL\Agent\backend"
python -m pytest -v
```
- **Observed Result**: **17 / 17 tests passed** across `test_rsi.py`, `test_aggregation_and_validation.py`, `test_strategy_entry_exit.py`, `test_backtest_and_api.py`, `test_broker_and_live.py`, `test_indicators_and_parity.py`, and `test_custom_pine_backtester.py`.

### Docker Deployment (PostgreSQL 16 + Redis 7)
```bash
cp .env.example .env
docker compose up --build -d
```
