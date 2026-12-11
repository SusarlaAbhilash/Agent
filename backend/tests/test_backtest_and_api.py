"""Backtest Engine, No-Look-Ahead, Futures Exclusion, and API Integration Tests (Section 23)."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.backtest.engine import _calculate_rsi_series, _compute_summary_stats, _run_single_leg_backtest, run_backtest
from app.config import IST
from app.data_pipeline.importer import import_1m_dataset
from app.db.base import Base
from app.db.models import BacktestResult, HistoricalCandle, Instrument
from app.db.session import get_db
from app.indicators.rsi import calculate_wilder_rsi
from app.main import app


def _build_deterministic_csvs(tmp_path: Path):
    # Create 1 day of 1m candles (100 minutes from 09:15) for NIFTY, CE, PE, plus a FUT row to test exclusion
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    spot_rows = ["timestamp,open,high,low,close,volume,oi,instrument_key"]
    opt_rows = ["timestamp,open,high,low,close,volume,oi,strike_price,option_type,expiry,trading_symbol,instrument_key,lot_size,weekly"]

    # Construct CE closes: drop for 18 bars (RSI < 30), then bounce on bar 19 (green, RSI crosses > 30),
    # then rally strongly so RSI crosses >= 60 around bar 32!
    ce_closes = (
        [200.0 - i * 2.5 for i in range(18)]  # 200 -> 157.5
        + [163.0, 168.0, 173.0, 178.0, 184.0, 190.0, 196.0, 203.0, 210.0, 218.0, 226.0, 235.0]
        + [234.0 - (i % 3) for i in range(70)]
    )
    # PE independently follows the same oversold/recovery pattern so both legs can trade.
    pe_closes = [150.0 + (value - 200.0) for value in ce_closes]

    for i in range(100):
        ts = (start + timedelta(minutes=i)).isoformat()
        spot_c = 26000.0 + (ce_closes[i] - 200.0) * 10.0
        spot_rows.append(f"{ts},{spot_c - 1},{spot_c + 2},{spot_c - 2},{spot_c},0,0,NSE_INDEX|Nifty 50")

        ce_c = ce_closes[i]
        ce_o = ce_c - 2.0 if i >= 18 else ce_c + 1.0  # green from bar 18 onward
        ce_h = max(ce_o, ce_c) + 1.0
        ce_l = min(ce_o, ce_c) - 1.0
        opt_rows.append(
            f"{ts},{ce_o},{ce_h},{ce_l},{ce_c},1000,{50000 + i * 100},25800.0,CE,2025-12-02,NIFTY 25800 CE 02 DEC 25,NSE_FO|46701|02-12-2025,75,True"
        )

        pe_c = pe_closes[i]
        pe_o = pe_c - 2.0 if i >= 18 else pe_c + 1.0
        opt_rows.append(
            f"{ts},{pe_o},{pe_c + 1},{pe_o - 1},{pe_c},900,{40000 + i * 50},25800.0,PE,2025-12-02,NIFTY 25800 PE 02 DEC 25,NSE_FO|46702|02-12-2025,75,True"
        )

    # Inject a NIFTY FUT row that MUST be rejected
    opt_rows.append(
        f"{start.isoformat()},26000,26010,25990,26005,5000,100000,,FUT,2025-12-30,NIFTY FUT 30 DEC 25,NSE_FO|49543|30-12-2025,75,False"
    )

    spot_file = tmp_path / "spot_1m.csv"
    opt_file = tmp_path / "options_1m.csv"
    spot_file.write_text("\n".join(spot_rows), encoding="utf-8")
    opt_file.write_text("\n".join(opt_rows), encoding="utf-8")
    return spot_file, opt_file


def test_import_backtest_both_no_lookahead_and_api(tmp_path: Path):
    db_path = tmp_path / "test.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", future=True, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)

    spot_file, opt_file = _build_deterministic_csvs(tmp_path)

    with Session() as db:
        res = import_1m_dataset(db, file_paths=[spot_file, opt_file], auto_aggregate_5m=True)
        assert res["status"] == "COMPLETED"
        assert res["records_rejected"] == 1  # NIFTY FUT rejected
        assert res["validation_report"]["aggregation_status"] == "PASS"
        assert res["validation_report"]["rsi_validation_status"] == "PASS"

        bt = run_backtest(
            db=db,
            trade_date="2025-11-26",
            expiry="2025-12-02",
            ce_strikes=[25800.0],
            pe_strikes=[25800.0],
            timeframe_mode="both",
        )
        assert bt["ordered_timeframes"] == ["1m", "5m"]
        sec_1m = bt["sections"]["1m"]
        sec_5m = bt["sections"]["5m"]

        # Both CE and PE may independently generate long-option trades.
        assert {trade["option_type"] for trade in sec_1m["trades"]} == {"CE", "PE"}
        for trade in sec_1m["trades"]:
            assert trade["entry_rsi"] > 30.0
            assert trade["exit_rsi"] >= 60.0
            leg_key = "ce_charts" if trade["option_type"] == "CE" else "pe_charts"
            leg_candles = sec_1m[leg_key]["25800"]["candles"]

            # Signals are confirmed at candle close and filled at the next candle open.
            entry_candle = next(c for c in leg_candles if c["timestamp"] == trade["entry_timestamp"])
            entry_signal = next(c for c in leg_candles if c["timestamp"] == trade["entry_signal_timestamp"])
            assert entry_candle["open"] == trade["entry_price"]
            assert entry_signal["close"] == trade["entry_signal_price"]
            assert entry_candle["marker"] == "ENTRY"
            assert entry_signal["entry_allowed"] is True

            exit_candle = next(c for c in leg_candles if c["timestamp"] == trade["exit_timestamp"])
            exit_signal = next(c for c in leg_candles if c["timestamp"] == trade["exit_signal_timestamp"])
            assert exit_candle["open"] == trade["exit_price"]
            assert exit_signal["close"] == trade["exit_signal_price"]
            assert exit_signal["rsi"] == trade["exit_rsi"]
            assert exit_candle["marker"] == "EXIT"

        # Signal-candle and next-open fill timestamps/prices must survive persistence.
        persisted = db.scalars(
            select(BacktestResult)
            .where(BacktestResult.run_id == bt["run_id"])
            .where(BacktestResult.timeframe == "1m")
        ).all()
        assert len(persisted) == len(sec_1m["trades"])
        persisted_by_key = {(item.option_type, item.strike_price): item for item in persisted}
        for trade in sec_1m["trades"]:
            saved = persisted_by_key[(trade["option_type"], trade["strike_price"])]
            assert saved.entry_signal_timestamp == trade["entry_signal_timestamp"]
            assert saved.entry_signal_price == trade["entry_signal_price"]
            assert saved.exit_signal_timestamp == trade["exit_signal_timestamp"]
            assert saved.exit_signal_price == trade["exit_signal_price"]

        # 5m section derived purely from 1m data
        assert len(sec_5m["nifty_chart"]["candles"]) == 20  # 100 mins = 20 complete 5m bars

        # Unverified expiry returns no-trade explanation rather than fabricating
        bt_bad_exp = run_backtest(
            db=db,
            trade_date="2025-11-26",
            expiry="2025-12-30",
            ce_strikes=[25800.0],
            pe_strikes=[],
            timeframe_mode="1m",
        )
        assert bt_bad_exp["sections"]["1m"]["no_trade_reports"][0]["reason"] == "Historical instrument mapping was not verified"

        # No-look-ahead test: add a future trading date (2025-11-27) and confirm 2025-11-26 trades are bit-for-bit identical
        db.add(
            HistoricalCandle(
                instrument_key="NSE_FO|46701|02-12-2025",
                trading_symbol="NIFTY 25800 CE 02 DEC 25",
                instrument_type="CE",
                strike_price=25800.0,
                option_type="CE",
                expiry="2025-12-02",
                trading_date="2025-11-27",
                timestamp="2025-11-27T09:15:00+05:30",
                epoch_sec=1764215100,
                open=999.0,
                high=999.0,
                low=999.0,
                close=999.0,
                volume=100.0,
                oi=100.0,
                lot_size=75,
                source_version="future_test",
            )
        )
        db.commit()
        bt_after_future = run_backtest(
            db=db,
            trade_date="2025-11-26",
            expiry="2025-12-02",
            ce_strikes=[25800.0],
            pe_strikes=[25800.0],
            timeframe_mode="1m",
        )
        assert bt_after_future["sections"]["1m"]["trades"] == sec_1m["trades"]

    # FastAPI endpoint integration check
    def _override_db():
        with Session() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/backtest/run",
            json={
                "trade_date": "2025-11-26",
                "expiry": "2025-12-02",
                "ce_strikes": [25800.0],
                "pe_strikes": [25800.0],
                "timeframe_mode": "both",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["ordered_timeframes"] == ["1m", "5m"]

        range_resp = client.post(
            "/api/backtest/run-range",
            json={
                "start_date": "2025-11-26",
                "end_date": "2025-11-26",
                "all_strikes": True,
                "timeframe_mode": "1m",
            },
        )
        assert range_resp.status_code == 200
        range_payload = range_resp.json()
        assert range_payload["requested_trading_days"] == 1
        assert range_payload["completed_trading_days"] == 1
        assert range_payload["daily_results"][0]["trade_date"] == "2025-11-26"
        assert range_payload["summary"]["1m"]["trades"] >= 2

        csv_resp = client.post(
            "/api/backtest/export-csv",
            json={
                "trade_date": "2025-11-26",
                "expiry": "2025-12-02",
                "ce_strikes": [25800.0],
                "pe_strikes": [25800.0],
                "timeframe_mode": "1m",
            },
        )
        assert csv_resp.status_code == 200
        assert "NIFTY 25800 CE" in csv_resp.text
    finally:
        app.dependency_overrides.clear()



def test_final_candle_entry_is_reported_unfilled_not_fabricated():
    instrument = Instrument(
        instrument_key="NSE_FO|99999|02-12-2025",
        trading_symbol="NIFTY 25800 CE 02 DEC 25",
        instrument_type="CE",
        option_type="CE",
        strike_price=25800.0,
        expiry="2025-12-02",
        lot_size=75,
        verified=True,
    )
    timestamp = datetime(2025, 11, 26, 15, 29, tzinfo=IST)
    epoch = int(timestamp.timestamp())
    candle = {
        "timestamp": timestamp.isoformat(),
        "epoch_sec": epoch,
        "trading_date": "2025-11-26",
        "open": 100.0,
        "high": 106.0,
        "low": 99.0,
        "close": 105.0,
        "volume": 1000.0,
        "oi": 50000.0,
        "rsi": 35.0,
        "prev_rsi": 25.0,
        "is_complete": True,
    }

    trades, annotated, reason = _run_single_leg_backtest(
        candles=[candle],
        opp_rsi_by_epoch={epoch: 55.0},
        nifty_rsi_by_epoch={epoch: (25.0, 35.0)},
        instrument=instrument,
        trade_date="2025-11-26",
        timeframe="1m",
        quantity=75,
        charges_per_trade=40.0,
        allow_incomplete_5m=False,
    )

    assert reason is None
    assert len(trades) == 1
    assert trades[0]["unresolved"] is True
    assert trades[0]["unfilled_entry"] is True
    assert trades[0]["entry_timestamp"] is None
    assert trades[0]["entry_price"] is None
    assert trades[0]["entry_signal_timestamp"] == timestamp.isoformat()
    assert annotated[0]["marker"] is None
    assert "no next candle" in trades[0]["exit_explanation"].lower()



def test_drawdown_uses_realized_exit_order_and_groups_simultaneous_exits():
    trades = [
        {
            "unresolved": False, "entry_epoch": 100, "exit_epoch": 300,
            "option_type": "CE", "strike_price": 25800,
            "gross_pnl": -100.0, "net_pnl": -100.0, "points": -1.0,
        },
        {
            "unresolved": False, "entry_epoch": 200, "exit_epoch": 200,
            "option_type": "PE", "strike_price": 25800,
            "gross_pnl": 200.0, "net_pnl": 200.0, "points": 2.0,
        },
        {
            "unresolved": False, "entry_epoch": 250, "exit_epoch": 300,
            "option_type": "PE", "strike_price": 25800,
            "gross_pnl": -50.0, "net_pnl": -50.0, "points": -0.5,
        },
    ]

    stats = _compute_summary_stats(trades)

    # Exit order is +200, then -150 at the same close timestamp.
    assert stats["net_pnl"] == 50.0
    assert stats["max_drawdown"] == 150.0



def test_incomplete_5m_bar_is_excluded_from_rsi_sequence():
    closes = [200.0 - index * 2.0 for index in range(18)]
    closes[15] = 500.0  # large partial-bar close must not enter the RSI series
    rows = []
    for index, close in enumerate(closes):
        complete = index != 15
        row = [None] * 12
        row[6] = close
        row[10] = complete
        rows.append(tuple(row))

    rsi_values, previous_values = _calculate_rsi_series(rows, "5m")

    complete_closes = [close for index, close in enumerate(closes) if index != 15]
    expected = calculate_wilder_rsi(complete_closes, 14)
    assert rsi_values[15] is None
    assert rsi_values[16] == expected[15]
    assert previous_values[16] == expected[14]



def test_exit_signal_on_entry_fill_candle_is_scheduled_for_following_open():
    instrument = Instrument(
        instrument_key="NSE_FO|99998|02-12-2025",
        trading_symbol="NIFTY 25800 CE 02 DEC 25",
        instrument_type="CE",
        option_type="CE",
        strike_price=25800.0,
        expiry="2025-12-02",
        lot_size=65,
        verified=True,
    )
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    candles = []
    for index, (open_price, close, prev_rsi, rsi) in enumerate([
        (100.0, 105.0, 25.0, 35.0),  # signal entry at close
        (110.0, 115.0, 35.0, 65.0),  # entry fills at open; exit signal at this close
        (125.0, 122.0, 65.0, 70.0),  # exit fills at open
    ]):
        ts = start + timedelta(minutes=index)
        candles.append({
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": "2025-11-26",
            "open": open_price,
            "high": max(open_price, close) + 1.0,
            "low": min(open_price, close) - 1.0,
            "close": close,
            "volume": 1000.0,
            "rsi": rsi,
            "prev_rsi": prev_rsi,
            "is_complete": True,
        })

    opposite = {candle["epoch_sec"]: 50.0 for candle in candles}
    nifty = {
        candles[0]["epoch_sec"]: (25.0, 35.0),
        candles[1]["epoch_sec"]: (35.0, 40.0),
        candles[2]["epoch_sec"]: (40.0, 45.0),
    }

    trades, annotated, reason = _run_single_leg_backtest(
        candles=candles,
        opp_rsi_by_epoch=opposite,
        nifty_rsi_by_epoch=nifty,
        instrument=instrument,
        trade_date="2025-11-26",
        timeframe="1m",
        quantity=65,
        charges_per_trade=40.0,
        allow_incomplete_5m=False,
    )

    assert reason is None
    assert len(trades) == 1
    trade = trades[0]
    assert trade["unresolved"] is False
    assert trade["entry_timestamp"] == candles[1]["timestamp"]
    assert trade["entry_price"] == 110.0
    assert trade["entry_signal_timestamp"] == candles[0]["timestamp"]
    assert trade["exit_signal_timestamp"] == candles[1]["timestamp"]
    assert trade["exit_timestamp"] == candles[2]["timestamp"]
    assert trade["exit_price"] == 125.0
    assert annotated[1]["marker"] == "ENTRY"
    assert annotated[2]["marker"] == "EXIT"

def test_no_trade_reasons_name_the_selected_leg_and_opposite_filter():
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)

    for option_type, opposite_type in (("CE", "PE"), ("PE", "CE")):
        instrument = Instrument(
            instrument_key=f"NSE_FO|{option_type}|02-12-2025",
            trading_symbol=f"NIFTY 25800 {option_type} 02 DEC 25",
            instrument_type=option_type,
            option_type=option_type,
            strike_price=25800.0,
            expiry="2025-12-02",
            lot_size=65,
            verified=True,
        )
        ts = start
        candle = {
            "timestamp": ts.isoformat(),
            "epoch_sec": int(ts.timestamp()),
            "trading_date": "2025-11-26",
            "open": 100.0,
            "high": 106.0,
            "low": 99.0,
            "close": 105.0,
            "volume": 1000.0,
            "rsi": 35.0,
            "prev_rsi": 25.0,
            "is_complete": True,
        }
        nifty_recovered = {candle["epoch_sec"]: (25.0, 35.0)}
        _, _, missing_opposite_reason = _run_single_leg_backtest(
            candles=[candle],
            opp_rsi_by_epoch={},
            nifty_rsi_by_epoch=nifty_recovered,
            instrument=instrument,
            trade_date="2025-11-26",
            timeframe="1m",
            quantity=65,
            charges_per_trade=40.0,
            allow_incomplete_5m=False,
        )
        assert missing_opposite_reason == f"Required {opposite_type} filter RSI was unavailable"

        nifty_not_recovered = {candle["epoch_sec"]: (35.0, 40.0)}
        _, _, nifty_reason = _run_single_leg_backtest(
            candles=[candle],
            opp_rsi_by_epoch={candle["epoch_sec"]: 50.0},
            nifty_rsi_by_epoch=nifty_not_recovered,
            instrument=instrument,
            trade_date="2025-11-26",
            timeframe="1m",
            quantity=65,
            charges_per_trade=40.0,
            allow_incomplete_5m=False,
        )
        assert nifty_reason == (
            f"NIFTY spot RSI did not recover above 30 on the same {option_type} signal timestamp"
        )
