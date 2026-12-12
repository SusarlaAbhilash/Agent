"""Automatic aggregation and RSI validation engine (Section 11)."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import IST
from app.data_pipeline.aggregator import normalize_to_5m_bucket_start
from app.db.models import DataValidationReport, GeneratedFiveMinCandle, HistoricalCandle
from app.indicators.rsi import calculate_wilder_rsi


def validate_5m_aggregation(
    db: Session,
    source_version: str,
    rejected_records: int = 0,
    duplicate_records: int = 0,
    invalid_records: int = 0,
    trading_dates: list[str] | None = None,
    instrument_keys: list[str] | None = None,
) -> DataValidationReport:
    """
    Validate generated 5m candles against 1m source data using bounded
    per-session memory. Also detects 5m intervals that are missing entirely.
    """
    if trading_dates:
        target_dates = sorted(set(trading_dates))
    else:
        date_query = select(HistoricalCandle.trading_date).distinct()
        if instrument_keys:
            date_query = date_query.where(HistoricalCandle.instrument_key.in_(instrument_keys))
        target_dates = list(db.scalars(date_query.order_by(HistoricalCandle.trading_date.asc())).all())

    failures: list[dict[str, Any]] = []
    aggregation_failure_count = 0
    seen_5m_keys: set[tuple[str, str]] = set()
    total_1m = 0
    total_5m = 0
    complete_count = 0
    incomplete_count = 0
    instrument_keys_1m: set[str] = set()
    instrument_keys_5m: set[str] = set()
    rsi_sample: list[GeneratedFiveMinCandle] = []
    rsi_sample_instrument: str | None = None

    def add_failure(item: dict[str, Any], *, is_rsi: bool = False) -> None:
        nonlocal aggregation_failure_count
        if not is_rsi:
            aggregation_failure_count += 1
        if len(failures) < 100:
            failures.append(item)

    for trade_date in target_dates:
        q1 = (
            select(HistoricalCandle)
            .where(HistoricalCandle.trading_date == trade_date)
            .order_by(HistoricalCandle.epoch_sec.asc())
        )
        q5 = (
            select(GeneratedFiveMinCandle)
            .where(GeneratedFiveMinCandle.trading_date == trade_date)
            .order_by(GeneratedFiveMinCandle.epoch_sec.asc())
        )
        if instrument_keys:
            q1 = q1.where(HistoricalCandle.instrument_key.in_(instrument_keys))
            q5 = q5.where(GeneratedFiveMinCandle.instrument_key.in_(instrument_keys))

        # Materialize only one trading session at a time rather than millions
        # of ORM entities for the entire historical year.
        rows_1m = db.scalars(q1).all()
        rows_5m = db.scalars(q5).all()
        total_1m += len(rows_1m)
        total_5m += len(rows_5m)
        instrument_keys_1m.update(row.instrument_key for row in rows_1m)
        instrument_keys_5m.update(row.instrument_key for row in rows_5m)

        expected_groups: dict[tuple[str, str, int], list[HistoricalCandle]] = defaultdict(list)
        for source in rows_1m:
            ts = datetime.fromisoformat(source.timestamp)
            ts = ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)
            bucket_epoch = int(normalize_to_5m_bucket_start(ts).timestamp())
            expected_groups[(source.instrument_key, source.trading_date, bucket_epoch)].append(source)

        actual_keys: set[tuple[str, str, int]] = set()
        for bar in rows_5m:
            if bar.is_complete:
                complete_count += 1
            else:
                incomplete_count += 1

            dup_key = (bar.instrument_key, bar.timestamp)
            if dup_key in seen_5m_keys:
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_duplicate_interval",
                    "reason": f"Duplicate 5m interval at {bar.timestamp}",
                })
            seen_5m_keys.add(dup_key)

            key = (bar.instrument_key, bar.trading_date, bar.epoch_sec)
            actual_keys.add(key)

            if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close) or bar.high < bar.low:
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "ohlc_consistency",
                    "reason": f"OHLC inconsistency at {bar.timestamp}: O={bar.open}, H={bar.high}, L={bar.low}, C={bar.close}",
                })

            src = expected_groups.get(key, [])
            if not src:
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "source_presence",
                    "reason": f"5m bar at {bar.timestamp} has no matching 1m source candles",
                })
                continue

            expiries = {source.expiry for source in src}
            dates = {source.trading_date for source in src}
            if len(expiries) > 1:
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_cross_expiry",
                    "reason": f"Cross-expiry aggregation detected at {bar.timestamp}: {expiries}",
                })
            if len(dates) > 1 or bar.trading_date not in dates:
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_cross_session",
                    "reason": f"Cross-session aggregation detected at {bar.timestamp}",
                })

            src_sorted = sorted(src, key=lambda row: row.epoch_sec)
            expected_slots = {bar.epoch_sec + offset * 60 for offset in range(5)}
            source_slots = {row.epoch_sec for row in src_sorted}
            expected_complete = len(source_slots) == 5 and source_slots == expected_slots

            expected_open = src_sorted[0].open
            expected_high = max(row.high for row in src_sorted)
            expected_low = min(row.low for row in src_sorted)
            expected_close = src_sorted[-1].close
            expected_volume = sum(row.volume for row in src_sorted)
            valid_ois = [row.oi for row in src_sorted if row.oi is not None]
            expected_oi = valid_ois[-1] if valid_ois else None
            expected_change_in_oi = (
                valid_ois[-1] - valid_ois[0]
                if len(valid_ois) >= 2
                else (0.0 if len(valid_ois) == 1 else None)
            )

            oi_mismatch = (
                expected_oi is not None
                and (bar.oi is None or abs(bar.oi - expected_oi) > 1e-6)
            )
            change_oi_mismatch = (
                expected_change_in_oi is None
                and bar.change_in_oi is not None
            ) or (
                expected_change_in_oi is not None
                and (bar.change_in_oi is None or abs(bar.change_in_oi - expected_change_in_oi) > 1e-6)
            )
            if (
                abs(bar.open - expected_open) > 1e-6
                or abs(bar.high - expected_high) > 1e-6
                or abs(bar.low - expected_low) > 1e-6
                or abs(bar.close - expected_close) > 1e-6
                or abs(bar.volume - expected_volume) > 1e-6
                or oi_mismatch
                or change_oi_mismatch
                or bar.source_candle_count != len(src_sorted)
                or bar.expiry != src_sorted[0].expiry
                or bar.is_complete != expected_complete
            ):
                add_failure({
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "ohlcv_oi_match",
                    "reason": f"5m OHLCV/OI/count/completeness mismatch against 1m source at {bar.timestamp}",
                })

            if rsi_sample_instrument is None:
                rsi_sample_instrument = bar.instrument_key
            if bar.instrument_key == rsi_sample_instrument and len(rsi_sample) < 30:
                rsi_sample.append(bar)

        # Ensure every source 1m bucket produced one generated 5m interval.
        for key in expected_groups.keys() - actual_keys:
            add_failure({
                "date": key[1],
                "instrument": key[0],
                "check": "missing_5m_interval",
                "reason": f"No generated 5m interval found at {datetime.fromtimestamp(key[2], tz=IST).isoformat()}",
            })

        # Release references to this session before loading the next day.
        del rows_1m, rows_5m, expected_groups, actual_keys

    rsi_ok = _verify_rsi_engine(rsi_sample)
    if not rsi_ok:
        add_failure({
            "date": "N/A",
            "instrument": "RSI_ENGINE",
            "check": "rsi_validation",
            "reason": "Wilder RSI(14) self-check failed",
        }, is_rsi=True)

    agg_status = "PASS" if aggregation_failure_count == 0 and total_1m > 0 else "FAIL"
    rsi_status = "PASS" if rsi_ok else "FAIL"
    readiness = "PASS" if agg_status == "PASS" and rsi_status == "PASS" and total_5m > 0 else "FAIL"

    report = DataValidationReport(
        report_id=f"val_{uuid.uuid4().hex[:12]}",
        source_version=source_version,
        original_1m_candles=total_1m,
        generated_5m_candles=total_5m,
        complete_5m_candles=complete_count,
        incomplete_5m_intervals=incomplete_count,
        rejected_records=rejected_records,
        duplicate_records=duplicate_records,
        invalid_records=invalid_records,
        aggregation_status=agg_status,
        rsi_validation_status=rsi_status,
        backtest_readiness_status=readiness,
        failures_json=failures,
        summary_json={
            "instruments_1m": len(instrument_keys_1m),
            "instruments_5m": len(instrument_keys_5m),
            "trading_days": len(target_dates),
            "aggregation_failure_count": aggregation_failure_count,
        },
    )
    db.add(report)
    db.commit()
    return report


def _verify_rsi_engine(rows_5m: list[GeneratedFiveMinCandle]) -> bool:
    # 1. Known Wilder reference series (15 increasing closes -> RSI = 100.0)
    up_series = [100.0 + i for i in range(16)]
    up_rsi = calculate_wilder_rsi(up_series, 14)
    if up_rsi[13] is not None or up_rsi[14] != 100.0 or up_rsi[15] != 100.0:
        return False
    # 2. Sample real 5m closes if available
    if len(rows_5m) >= 20:
        first_key = rows_5m[0].instrument_key
        closes = [r.close for r in rows_5m if r.instrument_key == first_key][:30]
        if len(closes) >= 15:
            vals = calculate_wilder_rsi(closes, 14)
            valid = [v for v in vals if v is not None]
            if not valid or any(v < 0.0 or v > 100.0 for v in valid):
                return False
    return True
