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
    Independently verify generated 5m candles against preserved 1m source candles
    on all 14 checks in Section 11 + RSI validation.
    """
    q1 = select(HistoricalCandle).order_by(HistoricalCandle.epoch_sec.asc())
    q5 = select(GeneratedFiveMinCandle).order_by(GeneratedFiveMinCandle.epoch_sec.asc())
    if trading_dates:
        q1 = q1.where(HistoricalCandle.trading_date.in_(trading_dates))
        q5 = q5.where(GeneratedFiveMinCandle.trading_date.in_(trading_dates))
    if instrument_keys:
        q1 = q1.where(HistoricalCandle.instrument_key.in_(instrument_keys))
        q5 = q5.where(GeneratedFiveMinCandle.instrument_key.in_(instrument_keys))

    rows_1m = db.scalars(q1).all()
    rows_5m = db.scalars(q5).all()

    # Build expected map directly from 1m source
    expected_groups: dict[tuple[str, str, int], list[HistoricalCandle]] = defaultdict(list)
    for r in rows_1m:
        ts = datetime.fromisoformat(r.timestamp).astimezone(IST)
        bucket_epoch = int(normalize_to_5m_bucket_start(ts).timestamp())
        expected_groups[(r.instrument_key, r.trading_date, bucket_epoch)].append(r)

    failures: list[dict[str, Any]] = []
    seen_5m_keys: set[tuple[str, str]] = set()
    complete_count = 0
    incomplete_count = 0

    for bar in rows_5m:
        if bar.is_complete:
            complete_count += 1
        else:
            incomplete_count += 1

        dup_key = (bar.instrument_key, bar.timestamp)
        if dup_key in seen_5m_keys:
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_duplicate_interval",
                    "reason": f"Duplicate 5m interval at {bar.timestamp}",
                }
            )
        seen_5m_keys.add(dup_key)

        # OHLC consistency checks
        if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close) or bar.high < bar.low:
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "ohlc_consistency",
                    "reason": f"OHLC inconsistency at {bar.timestamp}: O={bar.open}, H={bar.high}, L={bar.low}, C={bar.close}",
                }
            )

        src = expected_groups.get((bar.instrument_key, bar.trading_date, bar.epoch_sec), [])
        if not src:
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "source_presence",
                    "reason": f"5m bar at {bar.timestamp} has no matching 1m source candles",
                }
            )
            continue

        # Ensure no cross-session or cross-expiry mixing in source
        expiries = {s.expiry for s in src}
        dates = {s.trading_date for s in src}
        if len(expiries) > 1:
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_cross_expiry",
                    "reason": f"Cross-expiry aggregation detected at {bar.timestamp}: {expiries}",
                }
            )
        if len(dates) > 1 or bar.trading_date not in dates:
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "no_cross_session",
                    "reason": f"Cross-session aggregation detected at {bar.timestamp}",
                }
            )

        src_sorted = sorted(src, key=lambda x: x.epoch_sec)
        exp_open = src_sorted[0].open
        exp_high = max(s.high for s in src_sorted)
        exp_low = min(s.low for s in src_sorted)
        exp_close = src_sorted[-1].close
        exp_vol = sum(s.volume for s in src_sorted)
        valid_ois = [s.oi for s in src_sorted if s.oi is not None]
        exp_oi = valid_ois[-1] if valid_ois else None

        if (
            abs(bar.open - exp_open) > 1e-6
            or abs(bar.high - exp_high) > 1e-6
            or abs(bar.low - exp_low) > 1e-6
            or abs(bar.close - exp_close) > 1e-6
            or abs(bar.volume - exp_vol) > 1e-6
            or (exp_oi is not None and (bar.oi is None or abs(bar.oi - exp_oi) > 1e-6))
            or bar.source_candle_count != len(src_sorted)
            or bar.expiry != src_sorted[0].expiry
        ):
            failures.append(
                {
                    "date": bar.trading_date,
                    "instrument": bar.instrument_key,
                    "check": "ohlcv_oi_match",
                    "reason": f"Mismatch between 5m bar and 1m source at {bar.timestamp}",
                }
            )

    # RSI validation check on a known deterministic fixture + sample 5m closes
    rsi_ok = _verify_rsi_engine(rows_5m)
    if not rsi_ok:
        failures.append(
            {
                "date": "N/A",
                "instrument": "RSI_ENGINE",
                "check": "rsi_validation",
                "reason": "Wilder RSI(14) self-check failed",
            }
        )

    agg_status = "PASS" if len([f for f in failures if f["check"] != "rsi_validation"]) == 0 and len(rows_1m) > 0 else "FAIL"
    rsi_status = "PASS" if rsi_ok else "FAIL"
    readiness = "PASS" if agg_status == "PASS" and rsi_status == "PASS" and len(rows_5m) > 0 else "FAIL"

    report = DataValidationReport(
        report_id=f"val_{uuid.uuid4().hex[:12]}",
        source_version=source_version,
        original_1m_candles=len(rows_1m),
        generated_5m_candles=len(rows_5m),
        complete_5m_candles=complete_count,
        incomplete_5m_intervals=incomplete_count,
        rejected_records=rejected_records,
        duplicate_records=duplicate_records,
        invalid_records=invalid_records,
        aggregation_status=agg_status,
        rsi_validation_status=rsi_status,
        backtest_readiness_status=readiness,
        failures_json=failures[:100],
        summary_json={
            "instruments_1m": len({r.instrument_key for r in rows_1m}),
            "instruments_5m": len({r.instrument_key for r in rows_5m}),
            "trading_days": len({r.trading_date for r in rows_1m}),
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
