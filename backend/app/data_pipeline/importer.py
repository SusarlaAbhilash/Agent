"""Historical 1-minute data importer (CSV, Excel, JSON, Upstox JSON) + Manifest/Mapping support."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import IST, UNDERLYING_KEY, UNDERLYING_SYMBOL
from app.data_pipeline.aggregator import is_regular_session_minute, rebuild_5m_for_scope
from app.data_pipeline.validator import validate_5m_aggregation
from app.db.models import (
    AggregationJob,
    DailyAtmMapping,
    DataImportJob,
    DataValidationReport,
    HistoricalCandle,
    HistoricalExpiry,
    Instrument,
)
from app.logging_config import get_logger

logger = get_logger(__name__)


def _assert_materialized_file(path: Path) -> None:
    """Fail fast when Git LFS stored only a pointer instead of the actual dataset."""
    if not path.is_file():
        raise FileNotFoundError(f"Historical data file not found: {path}")
    try:
        with path.open("rb") as handle:
            header = handle.read(256).decode("utf-8", errors="ignore")
    except OSError as exc:
        raise ValueError(f"Unable to read historical data file {path}: {exc}") from exc
    if header.startswith("version https://git-lfs.github.com/spec/v1"):
        raise ValueError(
            f"{path.name} is a Git LFS pointer, not the actual historical dataset. "
            "Run 'git lfs install' and 'git lfs pull' in the repository, or upload the "
            "materialized CSV through Historical Data > Upload. Import was stopped to "
            "prevent a false-success import with zero or partial candles."
        )


def inspect_historical_file(file_path: str | Path) -> dict[str, Any]:
    """Inspect file schema, columns, timestamp convention, and sample rows before importing."""
    path = Path(file_path)
    _assert_materialized_file(path)

    ext = path.suffix.lower()
    if ext == ".csv":
        df = pd.read_csv(path, nrows=10)
    elif ext in {".xlsx", ".xls"}:
        df = pd.read_excel(path, nrows=10)
    elif ext == ".json":
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        rows = _extract_json_rows(raw)
        df = pd.DataFrame(rows[:10])
    else:
        raise ValueError(f"Unsupported file extension: {ext}")

    cols = list(df.columns)
    ts_samples = [str(v) for v in df.get("timestamp", pd.Series(dtype=str)).head(5).tolist()]
    convention = "candle_start"
    if ts_samples and any(s.endswith("15:30:00+05:30") or "09:16:00" in ts_samples[0] for s in ts_samples[:1]):
        convention = "candle_end_suspected"

    return {
        "file_path": str(path),
        "size_bytes": path.stat().st_size,
        "columns": cols,
        "timestamp_convention": convention,
        "sample_timestamps": ts_samples,
        "sample_rows": df.head(5).to_dict(orient="records"),
    }


def _extract_json_rows(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        # Upstox API v2/v3 response shape: {"status": "success", "data": {"candles": [[ts, o, h, l, c, v, oi], ...]}}
        if "data" in raw and isinstance(raw["data"], dict) and "candles" in raw["data"]:
            candles = raw["data"]["candles"]
            meta = raw.get("meta") or {}
            instrument_key = meta.get("instrument_key") or raw.get("instrument_key")
            if not instrument_key:
                raise ValueError(
                    "Upstox candle JSON is missing instrument_key metadata. "
                    "Add instrument_key and trading_symbol (plus strike_price, option_type, expiry for options) "
                    "to the JSON root or its meta object before importing."
                )
            trading_symbol = meta.get("trading_symbol") or raw.get("trading_symbol")
            if not trading_symbol:
                raise ValueError("Upstox candle JSON is missing trading_symbol metadata.")
            rows = []
            for c in candles:
                if isinstance(c, (list, tuple)) and len(c) >= 5:
                    rows.append(
                        {
                            "timestamp": c[0],
                            "open": c[1],
                            "high": c[2],
                            "low": c[3],
                            "close": c[4],
                            "volume": c[5] if len(c) > 5 else 0,
                            "oi": c[6] if len(c) > 6 else None,
                            "instrument_key": instrument_key,
                            "trading_symbol": trading_symbol,
                            "strike_price": meta.get("strike_price", raw.get("strike_price")),
                            "option_type": meta.get("option_type", raw.get("option_type")),
                            "expiry": meta.get("expiry", raw.get("expiry")),
                            "lot_size": meta.get("lot_size", raw.get("lot_size", 75)),
                            "expiry_type": meta.get("expiry_type", raw.get("expiry_type")),
                            "weekly": meta.get("weekly", raw.get("weekly")),
                        }
                    )
            return rows
        if "candles" in raw and isinstance(raw["candles"], list):
            return raw["candles"]
    raise ValueError("Unrecognized JSON candle structure")


def _parse_timestamp(raw_ts: Any, timestamp_convention: str) -> datetime | None:
    if raw_ts is None or (isinstance(raw_ts, float) and pd.isna(raw_ts)):
        return None
    try:
        ts = datetime.fromisoformat(str(raw_ts).strip())
    except ValueError:
        try:
            ts = pd.to_datetime(raw_ts).to_pydatetime()
        except Exception:
            return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=IST)
    else:
        ts = ts.astimezone(IST)
    if timestamp_convention == "candle_end":
        ts = ts - timedelta(minutes=1)
    return ts.replace(second=0, microsecond=0)


def _parse_optional_bool(value: Any) -> bool | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes", "y", "weekly"}:
        return True
    if normalized in {"false", "0", "no", "n", "monthly"}:
        return False
    return None


def _is_excluded_instrument(instrument_key: str, trading_symbol: str, option_type: Any) -> bool:
    key_u = instrument_key.upper()
    sym_u = trading_symbol.upper()
    opt_u = str(option_type or "").upper()
    if "FUT" in sym_u or "FUT" in key_u:
        return True
    if opt_u in {"FUT", "EQ"}:
        return True
    if key_u == UNDERLYING_KEY.upper() or "NIFTY 50" in sym_u:
        return False
    # NSE_FO keys are used by NIFTY and many stock/index derivatives; the
    # exchange segment alone is NOT proof that a contract belongs to NIFTY 50.
    # Keep only the NIFTY 50 weekly/monthly option symbol family.
    excluded_index_tokens = ("BANKNIFTY", "NIFTY BANK", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX")
    if opt_u in {"CE", "PE"} and sym_u.startswith("NIFTY ") and not any(token in sym_u for token in excluded_index_tokens):
        return False
    return True


def _upsert_ignore(db: Session, model: Any, rows: list[dict[str, Any]], conflict_cols: list[str]) -> int:
    if not rows:
        return 0
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    num_cols = max(1, len(rows[0]))
    if dialect == "postgresql":
        batch_size = 2000
    else:
        # Use the running SQLite library's actual bind-variable limit. The old
        # fixed 900-variable budget forced a 4.08M-row year import into ~100k
        # tiny INSERT statements on modern SQLite builds (32,766 bind limit).
        parameter_limit = 999
        try:
            raw_connection = db.connection().connection.driver_connection
            parameter_limit = int(raw_connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
        except (AttributeError, TypeError, ValueError, sqlite3.Error):
            pass
        safe_parameters = max(100, parameter_limit - 100)
        batch_size = max(1, min(5000, safe_parameters // num_cols))
    inserted_est = 0
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        if dialect == "postgresql":
            stmt = pg_insert(model).values(chunk).on_conflict_do_nothing(index_elements=conflict_cols)
        else:
            stmt = sqlite_insert(model).values(chunk).on_conflict_do_nothing(index_elements=conflict_cols)
        res = db.execute(stmt)
        inserted_est += max(0, res.rowcount or 0)
    return inserted_est


def _upsert_update(db: Session, model: Any, rows: list[dict[str, Any]], conflict_cols: list[str]) -> int:
    """Insert metadata rows or refresh all supplied non-key columns on conflict."""
    if not rows:
        return 0
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    num_cols = max(1, len(rows[0]))
    if dialect == "postgresql":
        batch_size = 2000
    else:
        parameter_limit = 999
        try:
            raw_connection = db.connection().connection.driver_connection
            parameter_limit = int(raw_connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
        except (AttributeError, TypeError, ValueError, sqlite3.Error):
            pass
        safe_parameters = max(100, parameter_limit - 100)
        batch_size = max(1, min(5000, safe_parameters // num_cols))

    changed = 0
    update_columns = [column for column in rows[0] if column not in conflict_cols and column != "id"]
    for offset in range(0, len(rows), batch_size):
        chunk = rows[offset : offset + batch_size]
        if dialect == "postgresql":
            insert_stmt = pg_insert(model).values(chunk)
        else:
            insert_stmt = sqlite_insert(model).values(chunk)
        update_values = {column: getattr(insert_stmt.excluded, column) for column in update_columns}
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=conflict_cols,
            set_=update_values,
        )
        result = db.execute(stmt)
        changed += max(0, result.rowcount or 0)
    return changed


def import_manifest_and_mapping(
    db: Session,
    manifest_path: str | Path | None = None,
    atm_mapping_path: str | Path | None = None,
) -> dict[str, int]:
    """Import historical contract manifest and daily ATM/expiry mapping."""
    counts = {"instruments": 0, "expiries": 0, "atm_mappings": 0}
    if manifest_path and Path(manifest_path).exists():
        df = pd.read_csv(manifest_path)
        inst_rows: list[dict[str, Any]] = []
        exp_set: dict[str, str] = {}
        for rec in df.to_dict(orient="records"):
            ikey = str(rec.get("instrument_key", "")).strip()
            sym = str(rec.get("trading_symbol", "")).strip()
            opt_type = str(rec.get("option_type", "")).strip().upper()
            if not ikey or _is_excluded_instrument(ikey, sym, opt_type):
                continue
            expiry = str(rec.get("expiry", "")).strip()
            exp_type = str(rec.get("expiry_type", "weekly")).strip()
            if expiry:
                exp_set[expiry] = exp_type
            inst_rows.append(
                {
                    "instrument_key": ikey,
                    "trading_symbol": sym,
                    "underlying": UNDERLYING_SYMBOL,
                    "instrument_type": opt_type,
                    "strike_price": float(rec["strike_price"]) if pd.notna(rec.get("strike_price")) else None,
                    "option_type": opt_type,
                    "expiry": expiry or None,
                    "expiry_type": exp_type,
                    "weekly_flag": bool(rec.get("weekly_flag")) if pd.notna(rec.get("weekly_flag")) else None,
                    "lot_size": int(rec.get("lot_size") or 75),
                    "exchange_token": str(rec.get("exchange_token", "")),
                    "source_api": str(rec.get("source_api", "")),
                    "verified": str(rec.get("status", "ok")).lower() == "ok",
                }
            )
        counts["instruments"] = _upsert_update(db, Instrument, inst_rows, ["instrument_key"])
        exp_rows = [
            {"expiry_date": e, "expiry_type": et, "underlying": UNDERLYING_SYMBOL, "source": "manifest", "verified": True}
            for e, et in sorted(exp_set.items())
        ]
        counts["expiries"] = _upsert_update(db, HistoricalExpiry, exp_rows, ["expiry_date"])

    if atm_mapping_path and Path(atm_mapping_path).exists():
        df_m = pd.read_csv(atm_mapping_path)
        map_rows = []
        for rec in df_m.to_dict(orient="records"):
            map_rows.append(
                {
                    "trade_date": str(rec["trade_date"]),
                    "expiry": str(rec["expiry"]),
                    "expiry_role": str(rec.get("expiry_role", "nearest")),
                    "expiry_type": str(rec.get("expiry_type", "weekly")),
                    "expiry_source": str(rec.get("expiry_source", "expired")),
                    "spot_ref_timestamp": str(rec.get("spot_ref_timestamp", "")),
                    "spot_ref_open": float(rec["spot_ref_open"]) if pd.notna(rec.get("spot_ref_open")) else None,
                    "strike_step": int(rec.get("strike_step") or 50),
                    "atm_strike": float(rec["atm_strike"]) if pd.notna(rec.get("atm_strike")) else None,
                    "strikes_csv": str(rec.get("strikes", "")),
                    "days_to_expiry": int(rec["days_to_expiry"]) if pd.notna(rec.get("days_to_expiry")) else None,
                    "contracts_expected": int(rec["contracts_expected"]) if pd.notna(rec.get("contracts_expected")) else None,
                    "contracts_found": int(rec["contracts_found"]) if pd.notna(rec.get("contracts_found")) else None,
                    "status": str(rec.get("status", "ok")),
                }
            )
        counts["atm_mappings"] = _upsert_update(
            db, DailyAtmMapping, map_rows, ["trade_date", "expiry", "expiry_role"]
        )
    db.commit()
    return counts


def _read_dataframe_chunks(path: Path, chunksize: int = 100_000):
    _assert_materialized_file(path)
    ext = path.suffix.lower()
    if ext == ".csv":
        yield from pd.read_csv(path, chunksize=chunksize, low_memory=False)
    elif ext in {".xlsx", ".xls"}:
        yield pd.read_excel(path)
    elif ext == ".json":
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        yield pd.DataFrame(_extract_json_rows(raw))
    else:
        raise ValueError(f"Unsupported format: {ext}")


def import_1m_dataset(
    db: Session,
    file_paths: list[str | Path],
    manifest_path: str | Path | None = None,
    atm_mapping_path: str | Path | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    timestamp_convention: str = "candle_start",
    source_version: str | None = None,
    auto_aggregate_5m: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """
    Import 1-minute NIFTY spot and CE/PE option datasets, preserving original 1m records,
    strictly excluding futures/non-NIFTY instruments, and automatically generating & validating 5m candles.
    """
    src_ver = source_version or f"v1m_{datetime.now(IST).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    job_id = job_id or f"imp_{uuid.uuid4().hex[:12]}"
    job = DataImportJob(
        job_id=job_id,
        status="RUNNING",
        source_files_json=[str(p) for p in file_paths],
        source_version=src_ver,
    )
    db.add(job)
    db.commit()

    total_rows = 0
    inserted_rows = 0
    duplicate_rows = 0
    rejected_rows = 0
    invalid_rows = 0
    touched_dates: set[str] = set()
    touched_keys: set[str] = set()
    instruments_cache: dict[str, dict[str, Any]] = {}
    expiries_cache: dict[str, dict[str, Any]] = {}

    try:
        meta_counts = import_manifest_and_mapping(db, manifest_path=manifest_path, atm_mapping_path=atm_mapping_path)

        # Ensure spot index instrument exists
        _upsert_ignore(
            db,
            Instrument,
            [
                {
                    "instrument_key": UNDERLYING_KEY,
                    "trading_symbol": UNDERLYING_SYMBOL,
                    "underlying": UNDERLYING_SYMBOL,
                    "instrument_type": "INDEX",
                    "strike_price": None,
                    "option_type": None,
                    "expiry": None,
                    "lot_size": 75,
                    "is_active": True,
                    "verified": True,
                }
            ],
            ["instrument_key"],
        )

        for fp in file_paths:
            path = Path(fp)
            if not path.exists():
                raise FileNotFoundError(f"Import file not found: {path}")

            for chunk in _read_dataframe_chunks(path):
                if chunk.empty:
                    continue
                total_rows += len(chunk)
                records_to_insert: list[dict[str, Any]] = []
                seen_in_chunk: set[tuple[str, str]] = set()

                for rec in chunk.to_dict(orient="records"):
                    raw_key = rec.get("instrument_key")
                    raw_symbol = rec.get("trading_symbol")
                    symbol_text = str(raw_symbol).strip() if pd.notna(raw_symbol) and str(raw_symbol).strip() else ""
                    if pd.isna(raw_key) or not str(raw_key).strip():
                        # Only infer the well-known NIFTY spot key from an explicit spot symbol.
                        # Never misclassify an option row with missing contract identity as spot.
                        if symbol_text.upper() in {"NIFTY 50", "NIFTY 50 INDEX"}:
                            ikey = UNDERLYING_KEY
                        else:
                            invalid_rows += 1
                            continue
                    else:
                        ikey = str(raw_key).strip()

                    opt_type = rec.get("option_type")
                    opt_type_clean = str(opt_type).strip().upper() if pd.notna(opt_type) and str(opt_type).strip() else None
                    sym = symbol_text or (UNDERLYING_SYMBOL if ikey == UNDERLYING_KEY else ikey)

                    if _is_excluded_instrument(ikey, sym, opt_type_clean):
                        rejected_rows += 1
                        continue

                    ts = _parse_timestamp(rec.get("timestamp"), timestamp_convention=timestamp_convention)
                    if ts is None:
                        invalid_rows += 1
                        continue

                    t_date = ts.date().isoformat()
                    if start_date and t_date < start_date:
                        continue
                    if end_date and t_date > end_date:
                        continue

                    if not is_regular_session_minute(ts):
                        invalid_rows += 1
                        continue

                    try:
                        o = float(rec["open"])
                        h = float(rec["high"])
                        low = float(rec["low"])
                        c = float(rec["close"])
                        vol = float(rec.get("volume") or 0.0)
                        oi = float(rec["oi"]) if pd.notna(rec.get("oi")) else None
                    except (KeyError, TypeError, ValueError):
                        invalid_rows += 1
                        continue

                    if o <= 0 or h <= 0 or low <= 0 or c <= 0 or h < max(o, c) or low > min(o, c) or h < low:
                        invalid_rows += 1
                        continue

                    iso_ts = ts.isoformat()
                    dedup_key = (ikey, iso_ts)
                    if dedup_key in seen_in_chunk:
                        duplicate_rows += 1
                        continue
                    seen_in_chunk.add(dedup_key)

                    inst_type = "INDEX" if ikey == UNDERLYING_KEY else (opt_type_clean or "CE")
                    strike = float(rec["strike_price"]) if pd.notna(rec.get("strike_price")) else None
                    expiry = str(rec["expiry"]).strip() if pd.notna(rec.get("expiry")) and str(rec.get("expiry")).strip() else None
                    lot_size = int(rec.get("lot_size") or 75)

                    weekly_flag = _parse_optional_bool(rec.get("weekly"))
                    expiry_type_raw = rec.get("expiry_type")
                    expiry_type = (
                        str(expiry_type_raw).strip().lower()
                        if pd.notna(expiry_type_raw) and str(expiry_type_raw).strip().lower() in {"weekly", "monthly"}
                        else ("weekly" if weekly_flag is True else "monthly" if weekly_flag is False else "unknown")
                    )
                    if expiry:
                        current_expiry = expiries_cache.get(expiry)
                        if current_expiry is None or (not current_expiry["verified"] and expiry_type != "unknown"):
                            expiries_cache[expiry] = {
                                "expiry_type": expiry_type,
                                "verified": expiry_type in {"weekly", "monthly"},
                            }
                    if ikey not in instruments_cache:
                        instruments_cache[ikey] = {
                            "instrument_key": ikey,
                            "trading_symbol": sym,
                            "underlying": UNDERLYING_SYMBOL,
                            "instrument_type": inst_type,
                            "strike_price": strike,
                            "option_type": opt_type_clean,
                            "expiry": expiry,
                            "expiry_type": expiry_type if expiry else None,
                            "weekly_flag": weekly_flag,
                            "lot_size": lot_size,
                            "is_active": False,
                            "verified": True,
                        }

                    touched_dates.add(t_date)
                    touched_keys.add(ikey)
                    records_to_insert.append(
                        {
                            "instrument_key": ikey,
                            "trading_symbol": sym,
                            "instrument_type": inst_type,
                            "strike_price": strike,
                            "option_type": opt_type_clean,
                            "expiry": expiry,
                            "trading_date": t_date,
                            "timestamp": iso_ts,
                            "epoch_sec": int(ts.timestamp()),
                            "open": o,
                            "high": h,
                            "low": low,
                            "close": c,
                            "volume": vol,
                            "oi": oi,
                            "lot_size": lot_size,
                            "source_version": src_ver,
                            "import_job_id": job_id,
                        }
                    )

                if records_to_insert:
                    added = _upsert_ignore(db, HistoricalCandle, records_to_insert, ["instrument_key", "timestamp"])
                    inserted_rows += added
                    duplicate_rows += max(0, len(records_to_insert) - added)
                    db.commit()

        if instruments_cache:
            _upsert_ignore(db, Instrument, list(instruments_cache.values()), ["instrument_key"])
        if expiries_cache:
            _upsert_ignore(
                db,
                HistoricalExpiry,
                [
                    {
                        "expiry_date": expiry_date,
                        "expiry_type": metadata["expiry_type"],
                        "underlying": UNDERLYING_SYMBOL,
                        "source": "import",
                        "verified": metadata["verified"],
                    }
                    for expiry_date, metadata in sorted(expiries_cache.items())
                ],
                ["expiry_date"],
            )
        db.commit()

        agg_summary: dict[str, int] = {}
        report: DataValidationReport | None = None
        if auto_aggregate_5m and touched_dates:
            agg_job_id = f"agg_{uuid.uuid4().hex[:12]}"
            agg_job = AggregationJob(
                job_id=agg_job_id,
                import_job_id=job_id,
                status="RUNNING",
                source_version=src_ver,
            )
            db.add(agg_job)
            db.commit()

            agg_summary = rebuild_5m_for_scope(
                db,
                source_version=src_ver,
                instrument_keys=sorted(touched_keys),
                trading_dates=sorted(touched_dates),
                aggregation_job_id=agg_job_id,
            )
            agg_job.status = "COMPLETED"
            agg_job.source_1m_count = agg_summary["source_1m_count"]
            agg_job.generated_5m_count = agg_summary["generated_5m_count"]
            agg_job.complete_5m_count = agg_summary["complete_5m_count"]
            agg_job.incomplete_5m_count = agg_summary["incomplete_5m_count"]
            agg_job.completed_at = datetime.now(IST)
            db.commit()

            report = validate_5m_aggregation(
                db,
                source_version=src_ver,
                rejected_records=rejected_rows,
                duplicate_records=duplicate_rows,
                invalid_records=invalid_rows,
                trading_dates=sorted(touched_dates),
                instrument_keys=sorted(touched_keys),
            )

        job.status = "COMPLETED"
        job.records_total = total_rows
        job.records_inserted = inserted_rows
        job.records_duplicates = duplicate_rows
        job.records_rejected = rejected_rows
        job.records_invalid = invalid_rows
        job.completed_at = datetime.now(IST)
        job.details_json = {
            "meta_counts": meta_counts,
            "requested_period": {"start": start_date, "end": end_date},
            "timestamp_convention": timestamp_convention,
            "touched_dates": sorted(touched_dates),
            "touched_dates_count": len(touched_dates),
            "touched_instruments_count": len(touched_keys),
            "aggregation": agg_summary,
            "validation_report_id": report.report_id if report else None,
        }
        db.commit()

        return {
            "job_id": job_id,
            "source_version": src_ver,
            "status": "COMPLETED",
            "records_total": total_rows,
            "records_inserted": inserted_rows,
            "records_duplicates": duplicate_rows,
            "records_rejected": rejected_rows,
            "records_invalid": invalid_rows,
            "aggregation": agg_summary,
            "validation_report": {
                "report_id": report.report_id,
                "original_1m_candles": report.original_1m_candles,
                "generated_5m_candles": report.generated_5m_candles,
                "complete_5m_candles": report.complete_5m_candles,
                "incomplete_5m_intervals": report.incomplete_5m_intervals,
                "rejected_records": report.rejected_records,
                "duplicate_records": report.duplicate_records,
                "invalid_records": report.invalid_records,
                "aggregation_status": report.aggregation_status,
                "rsi_validation_status": report.rsi_validation_status,
                "backtest_readiness_status": report.backtest_readiness_status,
                "failures": report.failures_json,
            }
            if report
            else None,
        }
    except Exception as exc:
        job.status = "FAILED"
        job.error_message = str(exc)
        job.completed_at = datetime.now(IST)
        db.commit()
        logger.exception("Historical dataset import failed")
        raise
