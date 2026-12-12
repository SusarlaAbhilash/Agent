"""Custom Pine Script Backtester v4/v5/v6, Single-Instrument CE/PE, Isolation & Accuracy Tests (Section 27)."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import IST
from app.data_pipeline.importer import import_1m_dataset
from app.db.base import Base
from app.db.models import CustomScriptRun, StrategyConfiguration
from app.db.session import get_db
from app.main import app
from app.pine_engine.backtester import run_custom_pine_backtest
from app.pine_engine.parser import compile_pine_script
from app.pine_engine.runtime import execute_pine_on_candles


def _seed_two_option_legs(tmp_path: Path):
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    spot_rows = ["timestamp,open,high,low,close,volume,oi,instrument_key"]
    opt_rows = ["timestamp,open,high,low,close,volume,oi,strike_price,option_type,expiry,trading_symbol,instrument_key,lot_size,weekly"]

    # PE drops first 18 bars then rallies strongly -> generates trade on PE
    pe_closes = (
        [200.0 - i * 2.5 for i in range(18)]
        + [163.0, 168.0, 174.0, 180.0, 187.0, 194.0, 202.0, 210.0, 218.0, 226.0, 235.0, 245.0]
        + [244.0 - (i % 2) for i in range(60)]
    )
    # CE stays flat -> no trade on CE
    ce_closes = [150.0 + (0.2 if i % 2 == 0 else -0.2) for i in range(90)]

    for i in range(90):
        ts = (start + timedelta(minutes=i)).isoformat()
        spot_rows.append(f"{ts},25800,25805,25795,25802,0,0,NSE_INDEX|Nifty 50")
        pe_c = pe_closes[i]
        pe_o = pe_c - 2.0 if i >= 18 else pe_c + 1.0
        opt_rows.append(
            f"{ts},{pe_o},{max(pe_o, pe_c)+1},{min(pe_o, pe_c)-1},{pe_c},1000,50000,25800.0,PE,2025-12-02,NIFTY 25800 PE 02 DEC 25,NSE_FO|46702|02-12-2025,75,True"
        )
        ce_c = ce_closes[i]
        opt_rows.append(
            f"{ts},{ce_c-0.2},{ce_c+0.5},{ce_c-0.5},{ce_c},1000,50000,25800.0,CE,2025-12-02,NIFTY 25800 CE 02 DEC 25,NSE_FO|46701|02-12-2025,75,True"
        )

    sf = tmp_path / "spot.csv"
    of = tmp_path / "opts.csv"
    sf.write_text("\n".join(spot_rows), encoding="utf-8")
    of.write_text("\n".join(opt_rows), encoding="utf-8")
    return sf, of


def test_pine_v4_v5_v6_compile_and_diagnostics():
    v4 = """//@version=4
study("V4 Test", overlay=true)
len = input(14, "Length")
r = rsi(close, len)
buySig = crossover(r, 30)
sellSig = crossunder(r, 60)
plotshape(buySig, title="Buy")
plotshape(sellSig, title="Sell")
"""
    c4 = compile_pine_script(v4)
    assert c4.compiled_ok is True
    assert c4.pine_version == 4
    assert c4.script_type == "indicator"
    assert "Buy" in c4.signal_outputs

    v6 = """//@version=6
strategy("V6 Test", overlay=true, process_orders_on_close=true)
r = ta.rsi(close, 14)
if ta.crossover(r, 30)
    strategy.entry("L", strategy.long)
if ta.crossover(r, 60)
    strategy.close("L")
"""
    c6 = compile_pine_script(v6)
    assert c6.compiled_ok is True
    assert c6.pine_version == 6
    assert c6.script_type == "strategy"

    # Unsupported function & negative look-ahead indexing fail with line/col diagnostics
    bad = """//@version=5
strategy("Bad", overlay=true)
x = request.security("NIFTY", "D", close[-1])
"""
    cb = compile_pine_script(bad)
    assert cb.compiled_ok is False
    assert any("request.security" in d.message and d.line == 3 for d in cb.diagnostics)
    assert any("Negative look-ahead" in d.message for d in cb.diagnostics)


def test_custom_pine_single_instrument_pe_both_and_isolation(tmp_path: Path):
    db_path = tmp_path / "pine_test.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", future=True, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    sf, of = _seed_two_option_legs(tmp_path)

    strategy_src = """//@version=5
strategy("Single PE RSI Strategy", overlay=true, process_orders_on_close=true)
rsiLen = input.int(14, "RSI Len")
var int entriesSeen = 0
r = ta.rsi(close, rsiLen)
plot(r, title="RSI")
if r[1] <= 30 and r > 30 and close > open
    entriesSeen := entriesSeen + 1
    strategy.entry("PE_Long", strategy.long)
if r[1] < 60 and r >= 60
    strategy.close("PE_Long")
"""

    indicator_only_src = """//@version=5
indicator("Visual Only EMA", overlay=true)
e = ta.ema(close, 9)
plot(e, title="EMA9")
"""

    indicator_mapped_src = """//@version=5
indicator("Mapped RSI Signals", overlay=true)
r = ta.rsi(close, 14)
buyCond = r[1] <= 30 and r > 30 and close > open
exitCond = r[1] < 60 and r >= 60
plotshape(buyCond, title="BuySig")
plotshape(exitCond, title="ExitSig")
"""

    with Session() as db:
        db.add(StrategyConfiguration(name="default", strategy_version="nifty_rsi_14_30_60_v1"))
        db.commit()
        import_1m_dataset(db, file_paths=[sf, of], auto_aggregate_5m=True)

        # 1. Single PE contract backtest in BOTH mode (1m first, 5m second)
        res1 = run_custom_pine_backtest(
            db=db,
            source_text=strategy_src,
            instrument_type="PE",
            expiry="2025-12-02",
            strike_price=25800.0,
            start_date="2025-11-26",
            end_date="2025-11-26",
            timeframe_mode="both",
            script_name="PE Custom",
        )
        assert res1["ordered_timeframes"] == ["1m", "5m"]
        assert res1["instrument"]["option_type"] == "PE"
        assert res1["instrument"]["strike_price"] == 25800.0
        assert len(res1["sections"]["1m"]["trades"]) >= 1
        t0 = res1["sections"]["1m"]["trades"][0]
        assert t0["option_type"] == "PE"
        assert t0["entry_price"] > 0
        assert t0["exit_price"] > t0["entry_price"]

        # 2. Repeatability: identical run produces identical trades
        res2 = run_custom_pine_backtest(
            db=db,
            source_text=strategy_src,
            instrument_type="PE",
            expiry="2025-12-02",
            strike_price=25800.0,
            start_date="2025-11-26",
            end_date="2025-11-26",
            timeframe_mode="both",
            script_name="PE Custom",
        )
        assert res2["sections"]["1m"]["trades"] == res1["sections"]["1m"]["trades"]

        # 3. Single CE contract (flat data) produces explicit NO TRADE banner
        res_ce = run_custom_pine_backtest(
            db=db,
            source_text=strategy_src,
            instrument_type="CE",
            expiry="2025-12-02",
            strike_price=25800.0,
            start_date="2025-11-26",
            end_date="2025-11-26",
            timeframe_mode="1m",
            script_name="CE Custom",
        )
        assert res_ce["sections"]["1m"]["trades"] == []
        assert "NO TRADE" in res_ce["sections"]["1m"]["no_trade_banner"]

        # 4. Visual-only indicator without mappings does NOT invent trades
        res_vis = run_custom_pine_backtest(
            db=db,
            source_text=indicator_only_src,
            instrument_type="PE",
            expiry="2025-12-02",
            strike_price=25800.0,
            start_date="2025-11-26",
            end_date="2025-11-26",
            timeframe_mode="1m",
        )
        assert res_vis["sections"]["1m"]["trades"] == []
        assert "visual" in res_vis["sections"]["1m"]["no_trade_reason"].lower()

        # 5. Indicator WITH explicit mapped entry/exit signals produces exact trades
        res_map = run_custom_pine_backtest(
            db=db,
            source_text=indicator_mapped_src,
            instrument_type="PE",
            expiry="2025-12-02",
            strike_price=25800.0,
            start_date="2025-11-26",
            end_date="2025-11-26",
            timeframe_mode="1m",
            execution_settings={
                "execution_model": "signal_candle_close",
                "entry_signal_name": "BuySig",
                "exit_signal_name": "ExitSig",
            },
        )
        assert len(res_map["sections"]["1m"]["trades"]) >= 1
        assert "User-mapped" in res_map["sections"]["1m"]["trades"][0]["entry_reason"]

        # 6. Persisted runs exist
        assert len(db.scalars(select(CustomScriptRun)).all()) == 5

    # API test for /api/pine/backtest and /api/rsi/parity-validate
    def _override():
        with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/pine/backtest",
            json={
                "script_name": "API PE Test",
                "source_text": strategy_src,
                "instrument_type": "PE",
                "expiry": "2025-12-02",
                "strike_price": 25800.0,
                "start_date": "2025-11-26",
                "end_date": "2025-11-26",
                "timeframe_mode": "both",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["ordered_timeframes"] == ["1m", "5m"]

        parity_resp = client.post("/api/rsi/parity-validate", json={"timeframe": "1m"})
        assert parity_resp.status_code == 200
        assert parity_resp.json()["status"] == "PASS"
    finally:
        app.dependency_overrides.clear()



def test_pine_warmup_bars_do_not_open_positions_before_requested_start():
    source = """//@version=5
strategy("Range-isolated strategy")
if close > 10
    strategy.entry("L", strategy.long)
if close < 5
    strategy.close("L")
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    timestamps = [
        datetime(2025, 11, 25, 15, 27, tzinfo=IST),
        datetime(2025, 11, 26, 9, 15, tzinfo=IST),
        datetime(2025, 11, 26, 9, 16, tzinfo=IST),
        datetime(2025, 11, 26, 9, 17, tzinfo=IST),
        datetime(2025, 11, 26, 9, 18, tzinfo=IST),
    ]
    prices = [
        (19.0, 20.0),
        (19.0, 20.0),
        (21.0, 22.0),
        (21.0, 4.0),
        (3.0, 4.0),
    ]
    candles = []
    for index, (timestamp, (open_price, close)) in enumerate(zip(timestamps, prices)):
        candles.append({
            "timestamp": timestamp.isoformat(),
            "epoch_sec": int(timestamp.timestamp()),
            "trading_date": timestamp.date().isoformat(),
            "open": open_price,
            "high": max(open_price, close) + 1.0,
            "low": min(open_price, close) - 1.0,
            "close": close,
            "volume": 1000.0,
            "oi": None,
        })

    result = execute_pine_on_candles(
        compiled=compiled,
        candles=candles,
        instrument_meta={
            "instrument_key": "NSE_FO|12345|02-12-2025",
            "trading_symbol": "NIFTY 25800 CE 02 DEC 25",
            "instrument_type": "CE",
            "option_type": "CE",
            "strike_price": 25800.0,
            "expiry": "2025-12-02",
            "lot_size": 65,
        },
        trade_start_epoch=candles[1]["epoch_sec"],
    )

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["entry_signal_candle"] == candles[1]["timestamp"]
    assert trade["entry_fill_time"] == candles[2]["timestamp"]
    assert trade["exit_fill_time"] == candles[4]["timestamp"]


def test_strategy_exit_profit_and_loss_are_tick_distances():
    source = """//@version=5
strategy("Tick Bracket")
if bar_index == 0
    strategy.entry("L", strategy.long)
if strategy.position_size > 0
    strategy.exit("X", "L", profit=10, loss=20)
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    times = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(3)]
    bars = [
        (100.0, 100.2, 99.8, 100.0),   # queue market entry
        (100.0, 100.2, 99.9, 100.1),   # fill at open, attach bracket at close
        (100.1, 100.7, 100.0, 100.5),  # 10 ticks = 0.50 points target
    ]
    candles = [
        {
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": o, "high": h, "low": low, "close": close,
            "volume": 1000.0, "oi": None,
        }
        for ts, (o, h, low, close) in zip(times, bars)
    ]

    result = execute_pine_on_candles(
        compiled=compiled,
        candles=candles,
        instrument_meta={"lot_size": 65, "tick_size": 0.05},
        execution_settings={"tick_size": 0.05},
    )

    assert len(result["trades"]) == 1
    assert result["trades"][0]["entry_price"] == 100.0
    assert result["trades"][0]["exit_price"] == 100.5
    assert result["trades"][0]["points"] == 0.5
    assert result["execution_assumptions"]["tick_size"] == 0.05


def test_strategy_exit_trailing_stop_activates_then_ratchets():
    source = """//@version=5
strategy("Trailing Stop")
if bar_index == 0
    strategy.entry("L", strategy.long)
if strategy.position_size > 0
    strategy.exit("X", "L", trail_points=10, trail_offset=4)
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    times = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(5)]
    bars = [
        (100.0, 100.1, 99.9, 100.0),   # queue market entry
        (100.0, 100.1, 99.9, 100.0),   # fill; configure 0.50 activation / 0.20 trail
        (100.1, 100.8, 100.4, 100.7),  # low first, activation at high; trail starts next bar
        (100.7, 100.9, 100.65, 100.8), # ratchet to 100.7; current low is above prior 100.6
        (100.8, 100.9, 100.65, 100.7), # existing 100.7 trail is touched
    ]
    candles = [
        {
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": o, "high": h, "low": low, "close": close,
            "volume": 1000.0, "oi": None,
        }
        for ts, (o, h, low, close) in zip(times, bars)
    ]

    result = execute_pine_on_candles(
        compiled=compiled,
        candles=candles,
        instrument_meta={"lot_size": 65, "tick_size": 0.05},
        execution_settings={"tick_size": 0.05},
    )

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["exit_price"] == 100.7
    assert "Trailing Stop" in trade["exit_reason"]
    assert result["execution_assumptions"]["trailing_stop_model"] == "OHLC-path approximation; no tick-level data"



def test_pine_pyramiding_is_rejected_instead_of_silently_under_simulated():
    source = """//@version=5
strategy("Unsupported Pyramiding", pyramiding=2)
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    ts = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    candles = [{
        "timestamp": ts.isoformat(),
        "epoch_sec": int(ts.timestamp()),
        "trading_date": ts.date().isoformat(),
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
        "volume": 1000.0, "oi": None,
    }]

    try:
        execute_pine_on_candles(compiled=compiled, candles=candles)
    except Exception as exc:
        assert "Pyramiding is not supported" in str(exc)
    else:
        raise AssertionError("Pyramiding must fail explicitly in the single-position runtime.")



def test_strategy_close_respects_from_entry_id():
    source = """//@version=5
strategy("Entry ID Close", process_orders_on_close=true)
if bar_index == 0
    strategy.entry("LONG_A", strategy.long)
if bar_index == 1
    strategy.close("LONG_B")
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    timestamps = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(3)]
    candles = [
        {
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
            "volume": 1000.0, "oi": None,
        }
        for ts in timestamps
    ]

    result = execute_pine_on_candles(compiled=compiled, candles=candles, instrument_meta={"lot_size": 65})

    assert len(result["trades"]) == 1
    assert result["trades"][0]["unresolved"] is True
    assert result["trades"][0]["exit_fill_time"] is None


def test_strategy_close_rejects_partial_quantity_instead_of_full_close():
    source = """//@version=5
strategy("Partial Close Guard", process_orders_on_close=true)
if bar_index == 0
    strategy.entry("L", strategy.long)
if bar_index == 1
    strategy.close("L", qty_percent=50)
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    timestamps = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(2)]
    candles = [
        {
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
            "volume": 1000.0, "oi": None,
        }
        for ts in timestamps
    ]

    try:
        execute_pine_on_candles(compiled=compiled, candles=candles, instrument_meta={"lot_size": 65})
    except Exception as exc:
        assert "Partial strategy.close qty_percent is not supported" in str(exc)
    else:
        raise AssertionError("Partial strategy.close must fail explicitly in the single-position runtime.")



def test_explicit_pine_qty_is_contract_count_and_converts_using_historical_lot_size():
    source = """//@version=5
strategy("Explicit Quantity", process_orders_on_close=true)
if bar_index == 0
    strategy.entry("L", strategy.long, qty=2)
if bar_index == 1
    strategy.close("L")
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    times = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(2)]
    candles = [
        {
            "timestamp": ts.isoformat(), "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
            "volume": 1000.0, "oi": None,
        }
        for ts in times
    ]
    result = execute_pine_on_candles(
        compiled=compiled,
        candles=candles,
        instrument_meta={"lot_size": 65},
        execution_settings={"lots": 1},
    )

    assert len(result["trades"]) == 1
    assert result["trades"][0]["quantity"] == 130


def test_pine_strategy_slippage_is_converted_from_ticks_when_ui_override_is_blank():
    source = """//@version=5
strategy("Declared Slippage", slippage=2)
if bar_index == 0
    strategy.entry("L", strategy.long)
if bar_index == 1
    strategy.close("L")
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    times = [datetime(2025, 11, 26, 9, 15, tzinfo=IST) + timedelta(minutes=i) for i in range(3)]
    prices = [
        (100.0, 100.2, 99.8, 100.0),
        (101.0, 102.0, 100.0, 101.0),
        (102.0, 103.0, 101.0, 102.0),
    ]
    candles = [
        {
            "timestamp": ts.isoformat(), "epoch_sec": int(ts.timestamp()),
            "trading_date": ts.date().isoformat(),
            "open": o, "high": h, "low": low, "close": close,
            "volume": 1000.0, "oi": None,
        }
        for ts, (o, h, low, close) in zip(times, prices)
    ]
    result = execute_pine_on_candles(
        compiled=compiled,
        candles=candles,
        instrument_meta={"lot_size": 65, "tick_size": 0.05},
        execution_settings={"lots": 0, "slippage": None},
    )

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["entry_price"] == 101.1
    assert trade["exit_price"] == 101.9
    assert result["execution_assumptions"]["slippage"] == 0.1
    assert result["execution_assumptions"]["slippage_source"] == "strategy_declared_ticks"


def test_unsupported_pine_default_qty_type_requires_explicit_lots_override():
    source = """//@version=5
strategy("Cash Quantity", default_qty_type=strategy.cash, default_qty_value=10000)
if bar_index == 0
    strategy.entry("L", strategy.long)
"""
    compiled = compile_pine_script(source)
    assert compiled.compiled_ok

    ts = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    candles = [{
        "timestamp": ts.isoformat(), "epoch_sec": int(ts.timestamp()),
        "trading_date": ts.date().isoformat(),
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
        "volume": 1000.0, "oi": None,
    }]

    try:
        execute_pine_on_candles(compiled=compiled, candles=candles, instrument_meta={"lot_size": 65})
    except Exception as exc:
        assert "default_qty_type=strategy.cash is not supported" in str(exc)
    else:
        raise AssertionError("Unsupported cash sizing must not be silently treated as fixed lots.")
