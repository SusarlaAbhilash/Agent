from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker

from app.config import IST
from app.data_pipeline.importer import import_1m_dataset
from app.db.base import Base
from app.db.models import DataImportJob, GeneratedFiveMinCandle, HistoricalCandle, HistoricalExpiry, Instrument
from app.main import api_historical_dates


def _write_spot_csv(path: Path, trading_dates: list[str]) -> Path:
    rows = ["timestamp,open,high,low,close,volume,oi,instrument_key,trading_symbol"]
    for trading_date in trading_dates:
        start = datetime.fromisoformat(f"{trading_date}T09:15:00").replace(tzinfo=IST)
        for minute in range(5):
            ts = (start + timedelta(minutes=minute)).isoformat()
            close = 25000.0 + minute
            rows.append(
                f"{ts},{close - 0.5},{close + 1},{close - 1},{close},1000,,"
                f"NSE_INDEX|Nifty 50,NIFTY 50"
            )
    path.write_text("\n".join(rows), encoding="utf-8")
    return path


def test_incremental_multi_year_import_appends_and_deduplicates_without_overwrite(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'incremental.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    old_day = "2024-12-02"
    new_day = "2026-12-02"
    outside_range_day = "2027-12-02"
    first_file = _write_spot_csv(tmp_path / "year_one.csv", [old_day])
    append_file = _write_spot_csv(
        tmp_path / "years_two_three.csv",
        [old_day, new_day, outside_range_day],
    )

    with Session() as db:
        first = import_1m_dataset(
            db,
            file_paths=[first_file],
            job_id="imp_incremental_first",
        )
        assert first["records_inserted"] == 5

        appended = import_1m_dataset(
            db,
            file_paths=[append_file],
            start_date=new_day,
            end_date=new_day,
            timestamp_convention="candle_start",
            job_id="imp_incremental_append",
        )
        assert appended["records_inserted"] == 5
        assert appended["records_duplicates"] == 0
        assert appended["aggregation"]["generated_5m_count"] == 1

        repeated = import_1m_dataset(
            db,
            file_paths=[_write_spot_csv(tmp_path / "repeat.csv", [new_day])],
            job_id="imp_incremental_repeat",
        )
        assert repeated["records_inserted"] == 0
        assert repeated["records_duplicates"] == 5

        total_1m = db.scalar(select(func.count(HistoricalCandle.id)))
        total_5m = db.scalar(select(func.count(GeneratedFiveMinCandle.id)))
        imported_dates = db.scalars(
            select(HistoricalCandle.trading_date).distinct().order_by(HistoricalCandle.trading_date)
        ).all()
        original_old_day = db.scalars(
            select(HistoricalCandle).where(HistoricalCandle.trading_date == old_day)
        ).all()
        append_job = db.scalar(
            select(DataImportJob).where(DataImportJob.job_id == "imp_incremental_append")
        )

        assert total_1m == 10
        assert total_5m == 2
        assert imported_dates == [old_day, new_day]
        assert len(original_old_day) == 5
        assert append_job is not None
        assert append_job.status == "COMPLETED"
        assert append_job.details_json["requested_period"] == {"start": new_day, "end": new_day}
        assert append_job.details_json["timestamp_convention"] == "candle_start"
        assert append_job.details_json["touched_dates"] == [new_day]

    engine.dispose()


def test_candle_end_upload_convention_shifts_to_candle_start(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'candle_end.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    file_path = tmp_path / "candle_end.csv"
    start = datetime(2026, 12, 2, 9, 16, tzinfo=IST)
    rows = ["timestamp,open,high,low,close,volume,instrument_key"]
    for minute in range(5):
        ts = (start + timedelta(minutes=minute)).isoformat()
        rows.append(f"{ts},100,101,99,100,10,NSE_INDEX|Nifty 50")
    file_path.write_text("\n".join(rows), encoding="utf-8")

    with Session() as db:
        result = import_1m_dataset(
            db,
            file_paths=[file_path],
            timestamp_convention="candle_end",
            job_id="imp_candle_end",
        )
        assert result["records_inserted"] == 5
        first_candle = db.scalar(
            select(HistoricalCandle).order_by(HistoricalCandle.epoch_sec.asc())
        )
        assert first_candle is not None
        assert first_candle.timestamp == "2026-12-02T09:15:00+05:30"

    engine.dispose()

def test_option_candle_without_instrument_key_is_rejected_not_misclassified_as_spot(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'missing_key.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    source = tmp_path / "option_missing_key.csv"
    source.write_text(
        "timestamp,open,high,low,close,volume,option_type,strike_price,expiry,trading_symbol\n"
        "2026-12-02T09:15:00+05:30,100,101,99,100,10,CE,26000,2026-12-31,NIFTY 26000 CE 31 DEC 26\n",
        encoding="utf-8",
    )

    with Session() as db:
        result = import_1m_dataset(db, file_paths=[source], job_id="imp_missing_option_key")
        assert result["records_inserted"] == 0
        assert result["records_invalid"] == 1
        assert db.scalar(select(func.count(HistoricalCandle.id))) == 0

    engine.dispose()


def test_upstox_json_requires_explicit_instrument_metadata():
    import pytest

    from app.data_pipeline.importer import _extract_json_rows

    payload = {"status": "success", "data": {"candles": [["2026-12-02T09:15:00+05:30", 100, 101, 99, 100, 10, 500] ]}}
    with pytest.raises(ValueError, match="missing instrument_key metadata"):
        _extract_json_rows(payload)

def test_uploaded_option_contract_preserves_monthly_expiry_and_false_weekly_flag(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'expiry_meta.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    source = tmp_path / "monthly_option.csv"
    rows = [
        "timestamp,open,high,low,close,volume,instrument_key,trading_symbol,option_type,strike_price,expiry,weekly,lot_size"
    ]
    start = datetime(2026, 12, 2, 9, 15, tzinfo=IST)
    for minute in range(5):
        timestamp = (start + timedelta(minutes=minute)).isoformat()
        rows.append(
            f"{timestamp},100,101,99,100,100,NSE_FO|123456|31-12-2026,"
            "NIFTY 26000 CE 31 DEC 26,CE,26000,2026-12-31,False,65"
        )
    source.write_text("\n".join(rows), encoding="utf-8")

    with Session() as db:
        result = import_1m_dataset(db, file_paths=[source], job_id="imp_monthly_expiry")
        instrument = db.scalar(
            select(Instrument).where(Instrument.instrument_key == "NSE_FO|123456|31-12-2026")
        )
        expiry = db.scalar(select(HistoricalExpiry).where(HistoricalExpiry.expiry_date == "2026-12-31"))

        assert result["records_inserted"] == 5
        assert instrument is not None
        assert instrument.weekly_flag is False
        assert instrument.expiry_type == "monthly"
        assert expiry is not None
        assert expiry.expiry_type == "monthly"
        assert expiry.verified is True

    engine.dispose()

def test_custom_pine_date_calendar_includes_option_only_sessions(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'option_dates.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    with Session() as db:
        db.add_all(
            [
                HistoricalCandle(
                    instrument_key="NSE_INDEX|Nifty 50",
                    trading_symbol="NIFTY 50",
                    instrument_type="INDEX",
                    trading_date="2026-12-09",
                    timestamp="2026-12-09T09:15:00+05:30",
                    epoch_sec=1796787900,
                    open=26000,
                    high=26001,
                    low=25999,
                    close=26000,
                    volume=1000,
                    lot_size=75,
                    source_version="test",
                ),
                HistoricalCandle(
                    instrument_key="NSE_FO|123456|10-12-2026",
                    trading_symbol="NIFTY 26000 PE 10 DEC 26",
                    instrument_type="PE",
                    strike_price=26000,
                    option_type="PE",
                    expiry="2026-12-10",
                    trading_date="2026-12-10",
                    timestamp="2026-12-10T09:15:00+05:30",
                    epoch_sec=1796874300,
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    volume=1000,
                    lot_size=65,
                    source_version="test",
                ),
            ]
        )
        db.commit()

        assert api_historical_dates(db=db) == ["2026-12-09"]
        assert api_historical_dates(include_options=True, db=db) == ["2026-12-10", "2026-12-09"]

    engine.dispose()
