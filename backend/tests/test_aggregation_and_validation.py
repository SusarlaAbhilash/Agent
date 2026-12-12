"""1m -> 5m Aggregation & Validation automated tests (Section 10, 11, 23)."""
from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.data_pipeline.aggregator import aggregate_1m_records_to_5m, rebuild_5m_for_scope
from app.data_pipeline.validator import validate_5m_aggregation
from app.db.base import Base
from app.db.models import GeneratedFiveMinCandle, HistoricalCandle


def _make_1m_row(
    ts: str,
    o: float,
    h: float,
    low: float,
    c: float,
    vol: float = 100.0,
    oi: float | None = 1000.0,
    key: str = "NSE_FO|1|02-12-2025",
    sym: str = "NIFTY 25800 CE 02 DEC 25",
    expiry: str = "2025-12-02",
    strike: float = 25800.0,
    opt: str = "CE",
):
    return {
        "instrument_key": key,
        "trading_symbol": sym,
        "instrument_type": opt,
        "strike_price": strike,
        "option_type": opt,
        "expiry": expiry,
        "trading_date": ts[:10],
        "timestamp": ts,
        "open": o,
        "high": h,
        "low": low,
        "close": c,
        "volume": vol,
        "oi": oi,
    }


def test_5m_ohlcv_oi_alignment_and_out_of_order_dedup():
    # Out-of-order + duplicate 09:16 + invalid 09:14 outside session
    rows = [
        _make_1m_row("2025-11-26T09:19:00+05:30", 140, 148, 138, 145, vol=50, oi=2500),
        _make_1m_row("2025-11-26T09:15:00+05:30", 130, 136, 129, 135, vol=100, oi=2000),
        _make_1m_row("2025-11-26T09:17:00+05:30", 137, 152, 134, 141, vol=200, oi=2200),
        _make_1m_row("2025-11-26T09:16:00+05:30", 135, 139, 125, 137, vol=150, oi=2100),
        _make_1m_row("2025-11-26T09:16:00+05:30", 999, 999, 999, 999, vol=999, oi=9999),  # dup ignored
        _make_1m_row("2025-11-26T09:18:00+05:30", 141, 143, 139, 140, vol=80, oi=2300),
        _make_1m_row("2025-11-26T09:14:00+05:30", 120, 125, 119, 122, vol=10, oi=1900),  # pre-market rejected
    ]

    bars, rejected = aggregate_1m_records_to_5m(rows, source_version="test_v1")
    assert len(rejected) == 1
    assert len(bars) == 1
    b = bars[0]
    assert b.timestamp == "2025-11-26T09:15:00+05:30"
    assert b.open == 130.0
    assert b.high == 152.0
    assert b.low == 125.0
    assert b.close == 145.0
    assert b.volume == 580.0
    # OI MUST be last snapshot (2500), NEVER summed, and change_in_oi = 2500 - 2000 = 500
    assert b.oi == 2500.0
    assert b.change_in_oi == 500.0
    assert b.source_candle_count == 5
    assert b.is_complete is True


def test_missing_candles_and_isolation_across_dates_and_expiries():
    rows = [
        # Missing 09:21 and 09:22 -> incomplete 09:20 bucket
        _make_1m_row("2025-11-26T09:20:00+05:30", 130, 135, 129, 132),
        _make_1m_row("2025-11-26T09:23:00+05:30", 132, 136, 131, 134),
        _make_1m_row("2025-11-26T09:24:00+05:30", 134, 137, 133, 136),
        # Different expiry on same timestamp must stay separate
        _make_1m_row("2025-11-26T09:20:00+05:30", 200, 205, 198, 202, expiry="2025-12-09", key="NSE_FO|2|09-12-2025"),
        # Different trading date must stay separate
        _make_1m_row("2025-11-27T09:20:00+05:30", 150, 155, 149, 152),
    ]
    bars, _ = aggregate_1m_records_to_5m(rows, source_version="test_v2")
    assert len(bars) == 3
    incomplete = [b for b in bars if b.trading_date == "2025-11-26" and b.expiry == "2025-12-02"][0]
    assert incomplete.is_complete is False
    assert incomplete.source_candle_count == 3
    assert "09:21" in (incomplete.incomplete_reason or "")
    assert "09:22" in (incomplete.incomplete_reason or "")


def test_db_rebuild_preserves_1m_and_detects_tamper():
    eng = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    with Session() as db:
        for m in range(15, 20):
            ts = f"2025-11-26T09:{m:02d}:00+05:30"
            db.add(
                HistoricalCandle(
                    instrument_key="NSE_INDEX|Nifty 50",
                    trading_symbol="NIFTY 50",
                    instrument_type="INDEX",
                    trading_date="2025-11-26",
                    timestamp=ts,
                    epoch_sec=1764128700 + (m - 15) * 60,
                    open=25800.0 + m,
                    high=25810.0 + m,
                    low=25795.0 + m,
                    close=25805.0 + m,
                    volume=0.0,
                    oi=0.0,
                    lot_size=75,
                    source_version="v1",
                )
            )
        db.commit()

        summary = rebuild_5m_for_scope(db, source_version="v1")
        assert summary["generated_5m_count"] == 1
        assert summary["complete_5m_count"] == 1
        # Original 1m rows strictly untouched
        assert len(db.scalars(select(HistoricalCandle)).all()) == 5

        report_ok = validate_5m_aggregation(db, source_version="v1")
        assert report_ok.aggregation_status == "PASS"
        assert report_ok.rsi_validation_status == "PASS"
        assert report_ok.backtest_readiness_status == "PASS"

        # Tamper 5m bar and ensure automatic validator catches it with FAIL
        bar = db.scalar(select(GeneratedFiveMinCandle))
        assert bar is not None
        bar.close = 99999.0
        db.commit()
        report_fail = validate_5m_aggregation(db, source_version="v1")
        assert report_fail.aggregation_status == "FAIL"
        assert report_fail.backtest_readiness_status == "FAIL"
        assert len(report_fail.failures_json) >= 1



def test_validator_detects_missing_generated_5m_interval_and_completeness_mismatch():
    eng = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    with Session() as db:
        for minute in range(15, 20):
            timestamp = f"2025-11-26T09:{minute:02d}:00+05:30"
            db.add(HistoricalCandle(
                instrument_key="NSE_INDEX|Nifty 50",
                trading_symbol="NIFTY 50",
                instrument_type="INDEX",
                trading_date="2025-11-26",
                timestamp=timestamp,
                epoch_sec=1764128700 + (minute - 15) * 60,
                open=25800.0 + minute,
                high=25810.0 + minute,
                low=25795.0 + minute,
                close=25805.0 + minute,
                volume=0.0,
                oi=0.0,
                lot_size=75,
                source_version="v1",
            ))
        db.commit()
        rebuild_5m_for_scope(db, source_version="v1")

        bar = db.scalar(select(GeneratedFiveMinCandle))
        assert bar is not None
        bar.is_complete = False
        db.commit()

        completeness_report = validate_5m_aggregation(db, source_version="v1")
        assert completeness_report.aggregation_status == "FAIL"
        assert any(item["check"] == "ohlcv_oi_match" for item in completeness_report.failures_json)

        db.delete(bar)
        db.commit()
        missing_report = validate_5m_aggregation(db, source_version="v1")
        assert missing_report.aggregation_status == "FAIL"
        assert any(item["check"] == "missing_5m_interval" for item in missing_report.failures_json)
