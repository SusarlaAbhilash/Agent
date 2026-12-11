"""Automatic 1-minute to 5-minute candle aggregation engine (Section 10)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import IST
from app.db.models import GeneratedFiveMinCandle, HistoricalCandle


@dataclass(frozen=True)
class FiveMinBar:
    instrument_key: str
    trading_symbol: str
    instrument_type: str
    strike_price: float | None
    option_type: str | None
    expiry: str | None
    trading_date: str
    timestamp: str
    epoch_sec: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    oi: float | None
    change_in_oi: float | None
    source_candle_count: int
    is_complete: bool
    incomplete_reason: str | None
    source_version: str


def normalize_to_5m_bucket_start(ts_ist: datetime) -> datetime:
    """Align timestamp in Asia/Kolkata to exchange 5m session grid starting at 09:15."""
    ts_local = ts_ist.astimezone(IST)
    floored_min = (ts_local.minute // 5) * 5
    return ts_local.replace(minute=floored_min, second=0, microsecond=0)


def is_regular_session_minute(ts_ist: datetime) -> bool:
    """NIFTY regular session is 09:15:00 through 15:29:00 candle starts (09:15-15:30)."""
    ts_local = ts_ist.astimezone(IST)
    minutes = ts_local.hour * 60 + ts_local.minute
    return (9 * 60 + 15) <= minutes <= (15 * 60 + 29)


def aggregate_1m_records_to_5m(
    candles_1m: list[dict[str, Any]],
    source_version: str,
) -> tuple[list[FiveMinBar], list[dict[str, Any]]]:
    """
    Pure deterministic 1m -> 5m aggregation engine.

    Rules enforced:
    - Never combines different trading_date, instrument_key, strike_price, option_type, or expiry.
    - Never aggregates across overnight periods or outside session boundaries.
    - Open = first 1m Open; High = max(1m High); Low = min(1m Low); Close = last 1m Close.
    - Volume = sum(1m Volume).
    - OI = last valid 1m OI snapshot (never summed); change_in_oi = last valid OI - first valid OI.
    - Detects missing 1m candles (expects all 5 distinct 1-minute slots in bucket); flags incomplete.
    """
    grouped: dict[tuple[str, str, str, float | None, str | None, int], dict[int, dict[str, Any]]] = defaultdict(dict)
    rejected: list[dict[str, Any]] = []

    for row in candles_1m:
        raw_ts = row["timestamp"]
        ts = datetime.fromisoformat(raw_ts) if isinstance(raw_ts, str) else raw_ts
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=IST)
        else:
            ts = ts.astimezone(IST)

        if not is_regular_session_minute(ts):
            rejected.append({"reason": "Outside NIFTY regular session (09:15-15:29)", "record": row})
            continue

        trading_date = row.get("trading_date") or ts.date().isoformat()
        if trading_date != ts.date().isoformat():
            rejected.append({"reason": "Trading date mismatch with IST timestamp", "record": row})
            continue

        inst_key = str(row["instrument_key"])
        expiry = row.get("expiry")
        strike = row.get("strike_price")
        opt_type = row.get("option_type")

        bucket_start = normalize_to_5m_bucket_start(ts)
        bucket_epoch = int(bucket_start.timestamp())
        minute_epoch = int(ts.replace(second=0, microsecond=0).timestamp())

        group_key = (inst_key, trading_date, expiry or "", strike, opt_type or "", bucket_epoch)
        # Deduplicate exact 1m slot keeping first deterministic record if duplicate arrives
        if minute_epoch not in grouped[group_key]:
            grouped[group_key][minute_epoch] = {**row, "_ts": ts, "_minute_epoch": minute_epoch}

    bars: list[FiveMinBar] = []
    for (inst_key, trading_date, expiry_str, strike, opt_type, bucket_epoch), slot_map in sorted(
        grouped.items(), key=lambda kv: (kv[0][1], kv[0][0], kv[0][5])
    ):
        ordered = [slot_map[k] for k in sorted(slot_map.keys())]
        first = ordered[0]
        last = ordered[-1]
        bucket_dt = datetime.fromtimestamp(bucket_epoch, tz=IST)

        expected_slots = {bucket_epoch + i * 60 for i in range(5)}
        present_slots = set(slot_map.keys())
        missing_slots = sorted(expected_slots - present_slots)
        count = len(ordered)
        is_complete = count == 5 and len(missing_slots) == 0
        incomplete_reason = None
        if not is_complete:
            missing_times = [datetime.fromtimestamp(s, tz=IST).strftime("%H:%M") for s in missing_slots]
            incomplete_reason = f"Missing {len(missing_slots)} of 5 1m candles ({', '.join(missing_times)})"

        valid_ois = [float(r["oi"]) for r in ordered if r.get("oi") is not None]
        last_oi = valid_ois[-1] if valid_ois else None
        change_in_oi = (valid_ois[-1] - valid_ois[0]) if len(valid_ois) >= 2 else (0.0 if len(valid_ois) == 1 else None)

        bars.append(
            FiveMinBar(
                instrument_key=inst_key,
                trading_symbol=str(first["trading_symbol"]),
                instrument_type=str(first["instrument_type"]),
                strike_price=strike,
                option_type=opt_type or None,
                expiry=expiry_str or None,
                trading_date=trading_date,
                timestamp=bucket_dt.isoformat(),
                epoch_sec=bucket_epoch,
                open=float(first["open"]),
                high=max(float(r["high"]) for r in ordered),
                low=min(float(r["low"]) for r in ordered),
                close=float(last["close"]),
                volume=sum(float(r.get("volume") or 0.0) for r in ordered),
                oi=last_oi,
                change_in_oi=change_in_oi,
                source_candle_count=count,
                is_complete=is_complete,
                incomplete_reason=incomplete_reason,
                source_version=source_version,
            )
        )

    return bars, rejected


def rebuild_5m_for_scope(
    db: Session,
    source_version: str,
    instrument_keys: list[str] | None = None,
    trading_dates: list[str] | None = None,
    aggregation_job_id: str | None = None,
) -> dict[str, int]:
    """
    Incremental or full DB rebuild of generated 5m candles from preserved 1m candles.
    Processes date-by-date with lightweight column queries so full-year datasets stay memory-efficient.
    Never modifies historical_candles (1m source of truth).
    """
    if trading_dates is None:
        date_q = select(HistoricalCandle.trading_date).distinct().order_by(HistoricalCandle.trading_date.asc())
        if instrument_keys:
            date_q = date_q.where(HistoricalCandle.instrument_key.in_(instrument_keys))
        target_dates = list(db.scalars(date_q).all())
    else:
        target_dates = sorted(set(trading_dates))

    total_1m = 0
    total_5m = 0
    total_complete = 0
    total_incomplete = 0

    for t_date in target_dates:
        query = (
            select(
                HistoricalCandle.instrument_key,
                HistoricalCandle.trading_symbol,
                HistoricalCandle.instrument_type,
                HistoricalCandle.strike_price,
                HistoricalCandle.option_type,
                HistoricalCandle.expiry,
                HistoricalCandle.trading_date,
                HistoricalCandle.timestamp,
                HistoricalCandle.open,
                HistoricalCandle.high,
                HistoricalCandle.low,
                HistoricalCandle.close,
                HistoricalCandle.volume,
                HistoricalCandle.oi,
            )
            .where(HistoricalCandle.trading_date == t_date)
            .order_by(HistoricalCandle.epoch_sec.asc())
        )
        if instrument_keys:
            query = query.where(HistoricalCandle.instrument_key.in_(instrument_keys))

        rows = db.execute(query).all()
        if not rows:
            continue

        records = [
            {
                "instrument_key": r[0],
                "trading_symbol": r[1],
                "instrument_type": r[2],
                "strike_price": r[3],
                "option_type": r[4],
                "expiry": r[5],
                "trading_date": r[6],
                "timestamp": r[7],
                "open": r[8],
                "high": r[9],
                "low": r[10],
                "close": r[11],
                "volume": r[12],
                "oi": r[13],
            }
            for r in rows
        ]
        bars, _ = aggregate_1m_records_to_5m(records, source_version=source_version)

        del_stmt = delete(GeneratedFiveMinCandle).where(GeneratedFiveMinCandle.trading_date == t_date)
        if instrument_keys:
            del_stmt = del_stmt.where(GeneratedFiveMinCandle.instrument_key.in_(instrument_keys))
        db.execute(del_stmt)

        db_objs = [
            GeneratedFiveMinCandle(
                instrument_key=b.instrument_key,
                trading_symbol=b.trading_symbol,
                instrument_type=b.instrument_type,
                strike_price=b.strike_price,
                option_type=b.option_type,
                expiry=b.expiry,
                trading_date=b.trading_date,
                timestamp=b.timestamp,
                epoch_sec=b.epoch_sec,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                oi=b.oi,
                change_in_oi=b.change_in_oi,
                source_candle_count=b.source_candle_count,
                is_complete=b.is_complete,
                incomplete_reason=b.incomplete_reason,
                source_version=b.source_version,
                aggregation_job_id=aggregation_job_id,
            )
            for b in bars
        ]
        db.bulk_save_objects(db_objs)
        db.commit()

        complete = sum(1 for b in bars if b.is_complete)
        total_1m += len(records)
        total_5m += len(bars)
        total_complete += complete
        total_incomplete += len(bars) - complete

    return {
        "source_1m_count": total_1m,
        "generated_5m_count": total_5m,
        "complete_5m_count": total_complete,
        "incomplete_5m_count": total_incomplete,
    }
