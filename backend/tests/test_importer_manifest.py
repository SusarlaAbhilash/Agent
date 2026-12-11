from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.data_pipeline.importer import import_manifest_and_mapping
from app.db.base import Base
from app.db.models import DailyAtmMapping, HistoricalExpiry, Instrument


def test_manifest_refreshes_existing_lot_size_expiry_and_daily_mapping(tmp_path):
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "instrument_key,trading_symbol,strike_price,option_type,expiry,expiry_type,weekly_flag,lot_size,exchange_token,source_api,status\n"
        "NSE_FO|12345|06-01-2026,NIFTY 25800 CE 06 JAN 26,25800,CE,2026-01-06,weekly,True,65,12345,expired_historical_candle,ok\n",
        encoding="utf-8",
    )
    mapping = tmp_path / "mapping.csv"
    mapping.write_text(
        "trade_date,spot_ref_timestamp,spot_ref_open,strike_step,atm_strike,strikes,expiry,expiry_role,expiry_type,expiry_source,days_to_expiry,contracts_expected,contracts_found,status\n"
        "2026-01-06,2026-01-06T09:15:00+05:30,25800,50,25800,25700;25750;25800;25850;25900,2026-01-06,nearest,weekly,expired,0,42,42,ok\n",
        encoding="utf-8",
    )

    with Session() as db:
        db.add(Instrument(
            instrument_key="NSE_FO|12345|06-01-2026",
            trading_symbol="NIFTY 25800 CE 06 JAN 26",
            underlying="NIFTY 50",
            instrument_type="CE",
            strike_price=25800.0,
            option_type="CE",
            expiry="2026-01-06",
            expiry_type="weekly",
            weekly_flag=True,
            lot_size=75,
            exchange_token="12345",
            source_api="old_import",
            is_active=True,
            verified=False,
        ))
        db.add(HistoricalExpiry(
            expiry_date="2026-01-06",
            expiry_type="monthly",
            underlying="NIFTY 50",
            source="old_import",
            verified=False,
        ))
        db.add(DailyAtmMapping(
            trade_date="2026-01-06",
            expiry="2026-01-06",
            expiry_role="nearest",
            expiry_type="monthly",
            expiry_source="unknown",
            spot_ref_timestamp="2026-01-06T09:15:00+05:30",
            spot_ref_open=25800.0,
            strike_step=50,
            atm_strike=25800.0,
            strikes_csv="",
            days_to_expiry=0,
            contracts_expected=40,
            contracts_found=30,
            status="warning",
        ))
        db.commit()

        counts = import_manifest_and_mapping(
            db,
            manifest_path=manifest,
            atm_mapping_path=mapping,
        )

        instrument = db.scalar(select(Instrument).where(Instrument.instrument_key == "NSE_FO|12345|06-01-2026"))
        expiry = db.scalar(select(HistoricalExpiry).where(HistoricalExpiry.expiry_date == "2026-01-06"))
        daily = db.scalar(
            select(DailyAtmMapping)
            .where(DailyAtmMapping.trade_date == "2026-01-06")
            .where(DailyAtmMapping.expiry == "2026-01-06")
            .where(DailyAtmMapping.expiry_role == "nearest")
        )

        assert counts["instruments"] == 1
        assert instrument is not None and instrument.lot_size == 65
        assert instrument.source_api == "expired_historical_candle"
        assert instrument.verified is True
        assert instrument.is_active is True
        assert expiry is not None and expiry.expiry_type == "weekly"
        assert expiry.source == "manifest" and expiry.verified is True
        assert daily is not None and daily.status == "ok"
        assert daily.contracts_expected == 42
        assert daily.contracts_found == 42
        assert daily.strikes_csv == "25700;25750;25800;25850;25900"
