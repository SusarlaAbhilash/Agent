"""FastAPI entry point for the NIFTY RSI Options Trading Platform."""
from __future__ import annotations

import json
import shutil
import threading
import uuid
from datetime import date
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.backtest.engine import export_backtest_csv, run_backtest
from app.cache.redis_client import cache_service
from app.config import STRATEGY_VERSION, UNDERLYING_KEY, get_settings
from app.data_pipeline.importer import import_1m_dataset, inspect_historical_file
from app.db.models import (
    AggregationJob,
    AuditLog,
    BacktestRun,
    ClosedTrade,
    CustomPineScript,
    CustomScriptRun,
    CustomScriptVersion,
    DailyAtmMapping,
    DataImportJob,
    DataValidationReport,
    GeneratedFiveMinCandle,
    HistoricalCandle,
    HistoricalExpiry,
    IndicatorSetting,
    OpenPosition,
    Order,
    Signal,
    StrategyConfiguration,
)
from app.db.session import get_db, get_session_factory, init_db
from app.indicators.rsi_parity import validate_tradingview_rsi_parity
from app.live.runtime import runtime
from app.logging_config import configure_logging, get_logger, log_buffer
from app.pine_engine.backtester import export_custom_backtest_csv, run_custom_pine_backtest, save_custom_script
from app.pine_engine.parser import COMPATIBILITY_MATRIX, compile_pine_script

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    init_db()
    logger.info("NIFTY RSI Options Trading Platform started")
    yield
    await runtime.stop_stream()


app = FastAPI(title="NIFTY RSI Options Trading Platform", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Pydantic Request Schemas ---

class InspectRequest(BaseModel):
    file_path: str


class ImportLocalRequest(BaseModel):
    file_paths: list[str]
    manifest_path: str | None = None
    atm_mapping_path: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    timestamp_convention: str = "candle_start"
    run_in_background: bool = True


class BacktestRequest(BaseModel):
    trade_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    expiry: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    ce_strikes: list[float] = Field(default_factory=list)
    pe_strikes: list[float] = Field(default_factory=list)
    all_strikes: bool = False
    timeframe_mode: Literal["1m", "5m", "both"] = "both"
    lots: int = Field(default=1, ge=1)
    charges_per_order: float = Field(default=20.0, ge=0.0)
    allow_incomplete_5m: bool = False


class BacktestRangeRequest(BaseModel):
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    expiry: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    ce_strikes: list[float] = Field(default_factory=list)
    pe_strikes: list[float] = Field(default_factory=list)
    all_strikes: bool = True
    timeframe_mode: Literal["1m", "5m", "both"] = "both"
    lots: int = Field(default=1, ge=1)
    charges_per_order: float = Field(default=20.0, ge=0.0)
    allow_incomplete_5m: bool = False


class SettingsUpdateRequest(BaseModel):
    paper_trading: bool | None = None
    live_trading_enabled: bool | None = None
    master_kill_switch: bool | None = None
    timeframe: str | None = None
    min_acceptable_premium: float | None = None
    preferred_replacement_premium: float | None = None
    lot_size: int | None = None
    lots_per_trade: int | None = None
    max_daily_capital: float | None = None
    max_capital_per_trade: float | None = None
    max_open_positions: int | None = None
    max_daily_loss: float | None = None
    brokerage_per_order: float | None = None


class ReplayStartRequest(BaseModel):
    trade_date: str
    speed_ms: int = 150


# --- Health ---

@app.get("/api/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
    return {
        "status": "ok",
        "strategy_version": STRATEGY_VERSION,
        "cache_backend": cache_service.backend_name,
        "paper_trading": cfg.paper_trading if cfg else True,
        "live_trading_enabled": cfg.live_trading_enabled if cfg else False,
        "master_kill_switch": cfg.master_kill_switch if cfg else False,
    }


# --- Historical Data & Validation ---

@app.post("/api/historical/inspect")
def api_inspect_file(req: InspectRequest) -> dict[str, Any]:
    try:
        return inspect_historical_file(req.file_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/historical/import")
def api_import_local(req: ImportLocalRequest) -> dict[str, Any]:
    if not req.file_paths:
        raise HTTPException(status_code=400, detail="file_paths cannot be empty")
    for p in req.file_paths:
        if not Path(p).exists():
            raise HTTPException(status_code=404, detail=f"File not found: {p}")

    if req.run_in_background:
        task_id = f"bg_{uuid.uuid4().hex[:10]}"

        def _bg_worker() -> None:
            factory = get_session_factory()
            with factory() as session:
                import_1m_dataset(
                    session,
                    file_paths=req.file_paths,
                    manifest_path=req.manifest_path,
                    atm_mapping_path=req.atm_mapping_path,
                    start_date=req.start_date,
                    end_date=req.end_date,
                    timestamp_convention=req.timestamp_convention,
                )

        threading.Thread(target=_bg_worker, daemon=True, name=task_id).start()
        return {"status": "ACCEPTED", "background_task": task_id, "message": "Import & 5m aggregation started in background"}

    factory = get_session_factory()
    with factory() as session:
        return import_1m_dataset(
            session,
            file_paths=req.file_paths,
            manifest_path=req.manifest_path,
            atm_mapping_path=req.atm_mapping_path,
            start_date=req.start_date,
            end_date=req.end_date,
            timestamp_convention=req.timestamp_convention,
        )


def _classify_historical_uploads(paths: list[Path]) -> tuple[list[Path], Path | None, Path | None, list[str]]:
    """Separate candle files from metadata/report files in a multi-file upload."""
    candle_files: list[Path] = []
    manifest_path: Path | None = None
    mapping_path: Path | None = None
    ignored: list[str] = []
    for path in paths:
        name = path.name.lower().replace("_", " ").replace("-", " ")
        if "contract manifest" in name or name.startswith("manifest "):
            manifest_path = path
        elif "daily atm mapping" in name or "atm mapping" in name:
            mapping_path = path
        elif "run summary" in name or name.endswith("summary.json"):
            ignored.append(path.name)
        elif ("nifty fut" in name or "future" in name) and path.suffix.lower() == ".csv":
            ignored.append(path.name)
        else:
            candle_files.append(path)
    return candle_files, manifest_path, mapping_path, ignored


@app.post("/api/historical/upload")
async def api_upload_historical(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    start_date: str | None = Form(default=None),
    end_date: str | None = Form(default=None),
    timestamp_convention: Literal["candle_start", "candle_end"] = Form(default="candle_start"),
) -> dict[str, Any]:
    start_date = start_date or None
    end_date = end_date or None
    try:
        parsed_start = date.fromisoformat(start_date) if start_date else None
        parsed_end = date.fromisoformat(end_date) if end_date else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format.") from exc
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise HTTPException(status_code=400, detail="Start date must be on or before end date.")
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one historical candle file.")

    settings = get_settings()
    upload_dir = settings.data_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_paths: list[Path] = []
    for upload in files:
        safe_name = Path(upload.filename or f"upload_{uuid.uuid4().hex[:8]}.csv").name
        dest = upload_dir / safe_name
        if dest.exists():
            dest = upload_dir / f"{dest.stem}_{uuid.uuid4().hex[:8]}{dest.suffix}"
        with dest.open("wb") as out:
            shutil.copyfileobj(upload.file, out)
        saved_paths.append(dest)

    candle_files, manifest_path, mapping_path, ignored_files = _classify_historical_uploads(saved_paths)
    if not candle_files:
        raise HTTPException(
            status_code=400,
            detail="No candle data file was uploaded. Select NIFTY spot and/or NIFTY options 1-minute CSV files.",
        )

    # Validate materialization before returning ACCEPTED. This prevents LFS
    # pointer text or summary/metadata CSVs from being mistaken for candles.
    for candidate in candle_files:
        try:
            inspect_historical_file(candidate)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Cannot import {candidate.name}: {exc}") from exc
    for metadata_file in (manifest_path, mapping_path):
        if metadata_file is not None:
            try:
                inspect_historical_file(metadata_file)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Cannot read metadata {metadata_file.name}: {exc}") from exc

    data_paths = [str(path) for path in candle_files]
    manifest_arg = str(manifest_path) if manifest_path else None
    mapping_arg = str(mapping_path) if mapping_path else None
    import_job_id = f"imp_{uuid.uuid4().hex[:12]}"

    def _run_upload_import() -> None:
        factory = get_session_factory()
        with factory() as session:
            import_1m_dataset(
                session,
                file_paths=data_paths,
                manifest_path=manifest_arg,
                atm_mapping_path=mapping_arg,
                start_date=start_date,
                end_date=end_date,
                timestamp_convention=timestamp_convention,
                job_id=import_job_id,
            )

    background_tasks.add_task(_run_upload_import)
    return {
        "status": "ACCEPTED",
        "job_id": import_job_id,
        "start_date": start_date,
        "end_date": end_date,
        "timestamp_convention": timestamp_convention,
        "files": [str(path) for path in saved_paths],
        "candle_files": [path.name for path in candle_files],
        "manifest_file": manifest_path.name if manifest_path else None,
        "mapping_file": mapping_path.name if mapping_path else None,
        "ignored_files": ignored_files,
        "storage_directory": str(upload_dir),
        "append_only": True,
        "message": "Uploaded source files are retained in DATA_DIR/uploads. New one-minute candles are appended; existing instrument/timestamp records are skipped as duplicates. Five-minute candles are rebuilt for affected dates and instruments.",
    }


def _repository_historical_dataset() -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    data_dir = repo_root / "historical_data" / "output_1m"
    required = {
        "spot": data_dir / "NIFTY_spot_1m.csv",
        "options": data_dir / "NIFTY_options_ATM10_1m.csv",
        "manifest": data_dir / "contract_manifest 1 min.csv",
        "mapping": data_dir / "daily_atm_mapping 1 min.csv",
        "summary": data_dir / "run_summary 1 min.json",
    }
    files: dict[str, Any] = {}
    for key, file_path in required.items():
        item: dict[str, Any] = {
            "name": file_path.name,
            "exists": file_path.is_file(),
            "size_bytes": file_path.stat().st_size if file_path.is_file() else 0,
            "git_lfs_pointer": False,
            "readable": False,
            "error": None,
        }
        if file_path.is_file() and key != "summary":
            try:
                inspect_historical_file(file_path)
                item["readable"] = True
            except Exception as exc:
                item["error"] = str(exc)
                item["git_lfs_pointer"] = "Git LFS pointer" in str(exc)
        elif file_path.is_file():
            item["readable"] = True
        files[key] = item

    report_summary = None
    summary_file = required["summary"]
    if summary_file.is_file():
        try:
            raw = json.loads(summary_file.read_text(encoding="utf-8"))
            report_summary = {
                "requested_period": raw.get("requested_period"),
                "options_coverage": raw.get("options_coverage"),
                "spot": raw.get("spot"),
                "candles": raw.get("candles"),
                "contracts": {
                    "planned": raw.get("contracts", {}).get("planned"),
                    "with_candles": raw.get("contracts", {}).get("with_candles"),
                    "status_counts": raw.get("contracts", {}).get("status_counts"),
                },
                "failures": raw.get("failures", {}).get("total"),
                "data_integrity": raw.get("data_integrity"),
            }
        except Exception as exc:
            files["summary"]["error"] = f"Could not parse report JSON: {exc}"

    return {
        "directory": str(data_dir),
        "files": files,
        "report_summary": report_summary,
        "can_import": all(
            files[key]["exists"] and files[key]["readable"] and not files[key]["git_lfs_pointer"]
            for key in ("spot", "options", "manifest", "mapping")
        ),
    }


@app.get("/api/historical/repository-dataset")
def api_repository_historical_dataset() -> dict[str, Any]:
    """Report the repository's bundled one-minute data and whether Git LFS content is materialized."""
    return _repository_historical_dataset()


@app.post("/api/historical/import-repository-dataset")
def api_import_repository_historical_dataset(background_tasks: BackgroundTasks) -> dict[str, Any]:
    dataset = _repository_historical_dataset()
    if not dataset["can_import"]:
        blockers = [
            f"{key}: {item['error'] or 'file missing'}"
            for key, item in dataset["files"].items()
            if key in {"spot", "options", "manifest", "mapping"}
            and (not item["exists"] or not item["readable"] or item["git_lfs_pointer"])
        ]
        raise HTTPException(
            status_code=400,
            detail="Repository historical dataset is not ready. " + "; ".join(blockers)
            + ". For Git LFS files, run 'git lfs install' and 'git lfs pull' in the repository checkout, then restart/refresh the app.",
        )

    files = dataset["files"]
    repo_root = Path(__file__).resolve().parents[2]
    data_dir = repo_root / "historical_data" / "output_1m"
    candle_paths = [
        data_dir / files["spot"]["name"],
        data_dir / files["options"]["name"],
    ]
    manifest_path = data_dir / files["manifest"]["name"]
    mapping_path = data_dir / files["mapping"]["name"]

    def _run_repository_import() -> None:
        factory = get_session_factory()
        with factory() as session:
            import_1m_dataset(
                session,
                file_paths=[str(path) for path in candle_paths],
                manifest_path=str(manifest_path),
                atm_mapping_path=str(mapping_path),
            )

    background_tasks.add_task(_run_repository_import)
    return {
        "status": "ACCEPTED",
        "data_directory": str(data_dir),
        "source_files": [path.name for path in candle_paths],
        "manifest_file": manifest_path.name,
        "mapping_file": mapping_path.name,
        "requested_period": (dataset.get("report_summary") or {}).get("requested_period"),
        "message": "Full repository dataset import and 5-minute aggregation started in the background.",
    }


@app.get("/api/historical/jobs")
def api_import_jobs(db: Session = Depends(get_db)) -> dict[str, Any]:
    imports = db.scalars(select(DataImportJob).order_by(DataImportJob.started_at.desc()).limit(25)).all()
    aggs = db.scalars(select(AggregationJob).order_by(AggregationJob.started_at.desc()).limit(25)).all()
    return {
        "import_jobs": [
            {
                "job_id": j.job_id,
                "status": j.status,
                "source_version": j.source_version,
                "source_files": j.source_files_json,
                "records_total": j.records_total,
                "records_inserted": j.records_inserted,
                "records_duplicates": j.records_duplicates,
                "records_rejected": j.records_rejected,
                "records_invalid": j.records_invalid,
                "error_message": j.error_message,
                "details": j.details_json,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
            }
            for j in imports
        ],
        "aggregation_jobs": [
            {
                "job_id": a.job_id,
                "import_job_id": a.import_job_id,
                "status": a.status,
                "source_version": a.source_version,
                "source_1m_count": a.source_1m_count,
                "generated_5m_count": a.generated_5m_count,
                "complete_5m_count": a.complete_5m_count,
                "incomplete_5m_count": a.incomplete_5m_count,
            }
            for a in aggs
        ],
    }


@app.get("/api/historical/validation-reports")
def api_validation_reports(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    reports = db.scalars(select(DataValidationReport).order_by(DataValidationReport.created_at.desc()).limit(20)).all()
    return [
        {
            "report_id": r.report_id,
            "source_version": r.source_version,
            "original_1m_candles": r.original_1m_candles,
            "generated_5m_candles": r.generated_5m_candles,
            "complete_5m_candles": r.complete_5m_candles,
            "incomplete_5m_intervals": r.incomplete_5m_intervals,
            "rejected_records": r.rejected_records,
            "duplicate_records": r.duplicate_records,
            "invalid_records": r.invalid_records,
            "aggregation_status": r.aggregation_status,
            "rsi_validation_status": r.rsi_validation_status,
            "backtest_readiness_status": r.backtest_readiness_status,
            "failures": r.failures_json,
            "summary": r.summary_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in reports
    ]


@app.get("/api/historical/readiness")
def api_backtest_readiness(
    trade_date: str | None = None,
    expiry: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    latest_report = None
    if not trade_date:
        latest_report = db.scalar(select(DataValidationReport).order_by(DataValidationReport.created_at.desc()).limit(1))

    spot_q = select(func.count(HistoricalCandle.id)).where(HistoricalCandle.instrument_key == UNDERLYING_KEY)
    spot5_q = select(func.count(GeneratedFiveMinCandle.id)).where(GeneratedFiveMinCandle.instrument_key == UNDERLYING_KEY)
    options_q = (
        select(func.count(HistoricalCandle.id))
        .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
        .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
    )
    if trade_date:
        spot_q = spot_q.where(HistoricalCandle.trading_date == trade_date)
        spot5_q = spot5_q.where(GeneratedFiveMinCandle.trading_date == trade_date)
        options_q = options_q.where(HistoricalCandle.trading_date == trade_date)
    if expiry:
        options_q = options_q.where(HistoricalCandle.expiry == expiry)

    spot_1m = db.scalar(spot_q) or 0
    spot_5m = db.scalar(spot5_q) or 0
    opt_1m = db.scalar(options_q) or 0

    if trade_date and expiry:
        mapped_for_day = db.scalar(
            select(DailyAtmMapping.id)
            .where(DailyAtmMapping.trade_date == trade_date)
            .where(DailyAtmMapping.expiry == expiry)
            .limit(1)
        )
        contract_for_day = db.scalar(
            select(HistoricalCandle.id)
            .where(HistoricalCandle.trading_date == trade_date)
            .where(HistoricalCandle.expiry == expiry)
            .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
            .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
            .limit(1)
        )
        exp_verified = bool(mapped_for_day or contract_for_day)
    else:
        exp_verified = bool(
            db.scalar(select(HistoricalExpiry).where(HistoricalExpiry.expiry_date == expiry)) if expiry else False
        )

    one_m_status = "PASS" if spot_1m > 0 else "FAIL"
    five_m_status = "PASS" if spot_5m > 0 else "FAIL"
    rsi_status = "PASS" if spot_1m >= 15 else "FAIL"
    if latest_report:
        one_m_status = latest_report.aggregation_status
        five_m_status = latest_report.aggregation_status
        rsi_status = latest_report.rsi_validation_status

    return {
        "one_m_data_validation": one_m_status,
        "five_m_aggregation_validation": five_m_status,
        "rsi_readiness": rsi_status,
        "historical_expiry_mapping": "PASS" if (exp_verified or not expiry) else "FAIL",
        "contract_availability": "PASS" if opt_1m > 0 else "FAIL",
        "counts": {"spot_1m": spot_1m, "spot_5m": spot_5m, "option_1m": opt_1m},
    }


@app.get("/api/historical/dates")
def api_historical_dates(
    include_options: bool = False,
    db: Session = Depends(get_db),
) -> list[str]:
    # Built-in RSI backtests default to spot-backed sessions because NIFTY RSI
    # is an entry confirmation. Single-instrument Pine tests may opt into dates
    # where only NIFTY option candles exist.
    query = select(HistoricalCandle.trading_date)
    if include_options:
        query = query.where(or_(
            HistoricalCandle.instrument_key == UNDERLYING_KEY,
            (HistoricalCandle.option_type.in_(["CE", "PE"]) & HistoricalCandle.trading_symbol.like("NIFTY %")),
        ))
    else:
        query = query.where(HistoricalCandle.instrument_key == UNDERLYING_KEY)
    return list(db.scalars(query.distinct().order_by(HistoricalCandle.trading_date.desc())).all())



@app.get("/api/historical/coverage")
def api_historical_coverage(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return actual imported NIFTY spot/option coverage by trading date."""
    rows = db.execute(
        select(
            HistoricalCandle.trading_date,
            func.count(HistoricalCandle.id).label("total_candles"),
            func.sum(case((HistoricalCandle.instrument_key == UNDERLYING_KEY, 1), else_=0)).label("spot_candles"),
            func.sum(case((HistoricalCandle.option_type.in_(["CE", "PE"]), 1), else_=0)).label("option_candles"),
        )
        .where(or_(
            HistoricalCandle.instrument_key == UNDERLYING_KEY,
            (HistoricalCandle.option_type.in_(["CE", "PE"]) & HistoricalCandle.trading_symbol.like("NIFTY %")),
        ))
        .group_by(HistoricalCandle.trading_date)
        .order_by(HistoricalCandle.trading_date.asc())
    ).all()
    days = [
        {
            "trading_date": row[0],
            "total_candles": int(row[1] or 0),
            "spot_candles": int(row[2] or 0),
            "option_candles": int(row[3] or 0),
        }
        for row in rows
    ]
    return {
        "trading_days": len(days),
        "first_date": days[0]["trading_date"] if days else None,
        "last_date": days[-1]["trading_date"] if days else None,
        "total_1m_candles": sum(day["total_candles"] for day in days),
        "days": days,
    }


@app.get("/api/historical/expiries")
def api_historical_expiries(trade_date: str | None = None, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    if trade_date:
        mapped = db.scalars(
            select(DailyAtmMapping).where(DailyAtmMapping.trade_date == trade_date).order_by(DailyAtmMapping.expiry.asc())
        ).all()
        if mapped:
            return [
                {
                    "expiry": m.expiry,
                    "expiry_role": m.expiry_role,
                    "expiry_type": m.expiry_type,
                    "atm_strike": m.atm_strike,
                    "status": m.status,
                }
                for m in mapped
            ]
        exps = db.scalars(
            select(HistoricalCandle.expiry)
            .where(HistoricalCandle.trading_date == trade_date)
            .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
            .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
            .where(HistoricalCandle.expiry.is_not(None))
            .distinct()
            .order_by(HistoricalCandle.expiry.asc())
        ).all()
        return [{"expiry": e, "expiry_role": "historical", "expiry_type": "weekly", "status": "ok"} for e in exps if e]

    exps = db.scalars(select(HistoricalExpiry).order_by(HistoricalExpiry.expiry_date.desc())).all()
    return [
        {"expiry": e.expiry_date, "expiry_role": "verified", "expiry_type": e.expiry_type, "status": "ok"} for e in exps
    ]


@app.get("/api/historical/strikes")
def api_historical_strikes(trade_date: str, expiry: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(
        select(
            HistoricalCandle.strike_price,
            HistoricalCandle.option_type,
            HistoricalCandle.instrument_key,
            HistoricalCandle.trading_symbol,
        )
        .where(HistoricalCandle.trading_date == trade_date)
        .where(HistoricalCandle.expiry == expiry)
        .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
        .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
        .distinct()
        .order_by(HistoricalCandle.strike_price.asc())
    ).all()
    ce = sorted({float(r[0]) for r in rows if r[1] == "CE" and r[0] is not None})
    pe = sorted({float(r[0]) for r in rows if r[1] == "PE" and r[0] is not None})
    return {"ce_strikes": ce, "pe_strikes": pe}


# --- Backtest ---

@app.post("/api/backtest/run")
def api_run_backtest(req: BacktestRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    from datetime import date as date_type

    try:
        trade_date_value = date_type.fromisoformat(req.trade_date)
        expiry_value = date_type.fromisoformat(req.expiry)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Trading date and expiry must be valid YYYY-MM-DD dates") from exc
    if expiry_value < trade_date_value:
        raise HTTPException(status_code=400, detail="Historical expiry must be on or after the trading date")

    ce_strikes = list(req.ce_strikes)
    pe_strikes = list(req.pe_strikes)
    if req.all_strikes:
        available = api_historical_strikes(req.trade_date, req.expiry, db)
        ce_strikes = available["ce_strikes"]
        pe_strikes = available["pe_strikes"]

    if not ce_strikes and not pe_strikes:
        raise HTTPException(status_code=400, detail="Select at least one CE or PE strike (or enable all_strikes)")

    result = run_backtest(
        db=db,
        trade_date=req.trade_date,
        expiry=req.expiry,
        ce_strikes=ce_strikes,
        pe_strikes=pe_strikes,
        timeframe_mode=req.timeframe_mode,
        lots=req.lots,
        charges_per_order=req.charges_per_order,
        allow_incomplete_5m=req.allow_incomplete_5m,
        persist=True,
    )
    cache_service.set_json(f"backtest:{result['run_id']}", result, ttl_seconds=3600)
    return result



@app.post("/api/backtest/run-range")
def api_run_backtest_range(req: BacktestRangeRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Run one independently resolved historical backtest for every available trading date in range."""
    from datetime import date as date_type

    try:
        start = date_type.fromisoformat(req.start_date)
        end = date_type.fromisoformat(req.end_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format") from exc
    if end < start:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")
    if req.timeframe_mode not in {"1m", "5m", "both"}:
        raise HTTPException(status_code=400, detail="timeframe_mode must be 1m, 5m, or both")
    if req.lots < 1:
        raise HTTPException(status_code=400, detail="lots must be at least 1")

    dates = db.scalars(
        select(HistoricalCandle.trading_date)
        .where(HistoricalCandle.trading_date >= req.start_date)
        .where(HistoricalCandle.trading_date <= req.end_date)
        .where(HistoricalCandle.instrument_key == UNDERLYING_KEY)
        .distinct()
        .order_by(HistoricalCandle.trading_date.asc())
    ).all()
    if not dates:
        raise HTTPException(status_code=404, detail="No NIFTY spot candles exist in the requested date range")

    daily_results: list[dict[str, Any]] = []
    skipped_dates: list[dict[str, str]] = []
    for trade_date in dates:
        expiry = req.expiry
        if not expiry:
            mapped = db.scalars(
                select(DailyAtmMapping.expiry)
                .where(DailyAtmMapping.trade_date == trade_date)
                .where(DailyAtmMapping.expiry_role == "nearest")
                .where(DailyAtmMapping.status == "ok")
                .where(DailyAtmMapping.expiry >= trade_date)
                .order_by(DailyAtmMapping.days_to_expiry.asc(), DailyAtmMapping.expiry.asc())
            ).all()
            if mapped:
                expiry = mapped[0]
            else:
                expiry = db.scalar(
                    select(HistoricalCandle.expiry)
                    .where(HistoricalCandle.trading_date == trade_date)
                    .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
                    .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
                    .where(HistoricalCandle.expiry.is_not(None))
                    .where(HistoricalCandle.expiry >= trade_date)
                    .order_by(HistoricalCandle.expiry.asc())
                    .limit(1)
                )
        if not expiry:
            skipped_dates.append({"trade_date": trade_date, "reason": "No expiry mapping or option candles"})
            continue

        ce_strikes = list(req.ce_strikes)
        pe_strikes = list(req.pe_strikes)
        if req.all_strikes:
            available = api_historical_strikes(trade_date, expiry, db)
            ce_strikes, pe_strikes = available["ce_strikes"], available["pe_strikes"]
        if not ce_strikes and not pe_strikes:
            skipped_dates.append({"trade_date": trade_date, "reason": f"No CE/PE contracts for expiry {expiry}"})
            continue

        full_result = run_backtest(
            db=db, trade_date=trade_date, expiry=expiry,
            ce_strikes=ce_strikes, pe_strikes=pe_strikes,
            timeframe_mode=req.timeframe_mode, lots=req.lots,
            charges_per_order=req.charges_per_order,
            allow_incomplete_5m=req.allow_incomplete_5m, persist=True,
            include_overlays=False,
        )
        # Keep range responses bounded: charts are loaded on demand through the
        # single-day endpoint when the user opens a particular session.
        daily_results.append({
            "run_id": full_result["run_id"],
            "trade_date": trade_date,
            "expiry": expiry,
            "ordered_timeframes": full_result["ordered_timeframes"],
            "sections": {
                tf: {
                    "summary": section["summary"],
                    "trades": section["trades"],
                    "no_trade_reports": section["no_trade_reports"],
                }
                for tf, section in full_result["sections"].items()
            },
        })

    timeframes = ["1m", "5m"] if req.timeframe_mode == "both" else [req.timeframe_mode]
    range_summary: dict[str, Any] = {}
    for tf in timeframes:
        trades = [
            trade
            for day in daily_results
            if tf in day.get("sections", {})
            for trade in day["sections"][tf].get("trades", [])
        ]
        closed_trades = [
            trade for trade in trades
            if not trade.get("unresolved") and trade.get("net_pnl") is not None
        ]
        unresolved_trades = [trade for trade in trades if trade.get("unresolved")]
        net_values = [float(trade["net_pnl"]) for trade in closed_trades]
        gross_values = [float(trade.get("gross_pnl") or 0.0) for trade in closed_trades]
        wins = [value for value in net_values if value > 0]
        losses = [value for value in net_values if value < 0]
        gross_profit = sum(value for value in gross_values if value > 0)
        gross_loss = sum(value for value in gross_values if value < 0)

        # Realized equity is booked at exit time; same-candle exits are grouped
        # to avoid arbitrary row ordering changing peak-to-trough drawdown.
        pnl_by_exit: dict[tuple[int, Any], float] = {}
        for trade in closed_trades:
            exit_epoch = trade.get("exit_epoch")
            event_key = (
                (0, float(exit_epoch))
                if exit_epoch is not None
                else (1, str(trade.get("exit_timestamp") or ""))
            )
            pnl_by_exit[event_key] = pnl_by_exit.get(event_key, 0.0) + float(trade["net_pnl"])

        equity = 0.0
        peak = 0.0
        max_drawdown = 0.0
        for event_key in sorted(pnl_by_exit):
            equity += pnl_by_exit[event_key]
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, peak - equity)

        range_summary[tf] = {
            "trading_days": sum(1 for result in daily_results if tf in result["sections"]),
            "trades": len(closed_trades),
            "unresolved_trades": len(unresolved_trades),
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate": round((len(wins) / len(closed_trades) * 100.0), 2) if closed_trades else 0.0,
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": round(gross_profit / abs(gross_loss), 3) if gross_loss else None,
            "net_pnl": round(sum(net_values), 2),
            "average_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "average_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "max_drawdown": round(max_drawdown, 2),
        }

    return {
        "start_date": req.start_date, "end_date": req.end_date,
        "requested_trading_days": len(dates),
        "completed_trading_days": len(daily_results),
        "skipped_dates": skipped_dates,
        "daily_results": daily_results,
        "summary": range_summary,
    }

@app.post("/api/backtest/export-csv")
def api_export_backtest_csv(req: BacktestRequest, db: Session = Depends(get_db)) -> PlainTextResponse:
    res = api_run_backtest(req, db)
    csv_text = export_backtest_csv(res)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=backtest_{req.trade_date}_{req.timeframe_mode}.csv"},
    )


@app.get("/api/backtest/runs")
def api_list_backtest_runs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    runs = db.scalars(select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(25)).all()
    return [
        {
            "run_id": r.run_id,
            "strategy_version": r.strategy_version,
            "source_data_version": r.source_data_version,
            "trade_date": r.trade_date,
            "expiry": r.expiry,
            "timeframe_mode": r.timeframe_mode,
            "ce_strikes": r.ce_strikes_json,
            "pe_strikes": r.pe_strikes_json,
            "summary": r.summary_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in runs
    ]


# --- Live Dashboard, Option Chain, Positions, Settings, Logs ---

@app.get("/api/live/dashboard")
def api_live_dashboard(timeframe: str = "1m", db: Session = Depends(get_db)) -> dict[str, Any]:
    return runtime.get_dashboard_snapshot(db, timeframe=timeframe)


@app.get("/api/live/option-chain")
def api_option_chain(trade_date: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    chain = runtime.refresh_option_chain_from_db(db, trade_date=trade_date)
    return {
        "expiry": runtime.active_expiry,
        "selected_ce": runtime.selected_ce.__dict__ if runtime.selected_ce else None,
        "selected_pe": runtime.selected_pe.__dict__ if runtime.selected_pe else None,
        "rows": chain,
    }


@app.post("/api/live/start-replay")
async def api_start_replay(req: ReplayStartRequest) -> dict[str, Any]:
    await runtime.start_replay_stream(trade_date=req.trade_date, speed_ms=req.speed_ms)
    return {"status": "STARTED", "mode": "replay", "trade_date": req.trade_date}


@app.post("/api/live/stop")
async def api_stop_stream() -> dict[str, Any]:
    await runtime.stop_stream()
    return {"status": "STOPPED"}


@app.get("/api/positions/open")
def api_open_positions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(OpenPosition).order_by(OpenPosition.opened_at.desc())).all()
    return [
        {
            "trade_id": p.trade_id,
            "mode": p.mode,
            "instrument_key": p.instrument_key,
            "trading_symbol": p.trading_symbol,
            "option_type": p.option_type,
            "strike_price": p.strike_price,
            "expiry": p.expiry,
            "timeframe": p.timeframe,
            "quantity": p.quantity,
            "entry_signal_timestamp": p.entry_signal_timestamp,
            "entry_signal_close": p.entry_signal_close,
            "entry_price": p.entry_price,
            "entry_rsi": p.entry_rsi,
            "current_ltp": p.current_ltp,
            "current_rsi": p.current_rsi,
            "unrealized_pnl": p.unrealized_pnl,
            "exit_condition_status": p.exit_condition_status,
        }
        for p in rows
    ]


@app.get("/api/positions/closed")
def api_closed_positions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(ClosedTrade).order_by(ClosedTrade.closed_at.desc()).limit(200)).all()
    return [
        {
            "trade_id": t.trade_id,
            "mode": t.mode,
            "instrument_key": t.instrument_key,
            "trading_symbol": t.trading_symbol,
            "option_type": t.option_type,
            "strike_price": t.strike_price,
            "expiry": t.expiry,
            "timeframe": t.timeframe,
            "quantity": t.quantity,
            "entry_timestamp": t.entry_timestamp,
            "exit_timestamp": t.exit_timestamp,
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "entry_rsi": t.entry_rsi,
            "exit_rsi": t.exit_rsi,
            "gross_pnl": t.gross_pnl,
            "charges": t.charges,
            "net_pnl": t.net_pnl,
            "exit_reason": t.exit_reason,
        }
        for t in rows
    ]


@app.post("/api/positions/{trade_id}/close")
def api_manual_close_position(trade_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    pos = db.scalar(select(OpenPosition).where(OpenPosition.trade_id == trade_id))
    if pos is None:
        raise HTTPException(status_code=404, detail=f"Open position not found: {trade_id}")
    from datetime import datetime
    from app.config import IST

    res = runtime.execution_engine.close_position(
        db,
        trade_id=trade_id,
        exit_signal_timestamp=datetime.now(IST).isoformat(),
        exit_reference_price=pos.current_ltp,
        exit_rsi=pos.current_rsi,
        exit_reason="Manual close requested by user",
    )
    return res


@app.post("/api/positions/reconcile")
def api_reconcile_positions(db: Session = Depends(get_db)) -> dict[str, Any]:
    return runtime.execution_engine.reconcile_positions(db)


@app.get("/api/orders")
def api_orders(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(Order).order_by(Order.created_at.desc()).limit(200)).all()
    return [
        {
            "order_id": o.order_id,
            "broker_order_id": o.broker_order_id,
            "trade_id": o.trade_id,
            "mode": o.mode,
            "side": o.side,
            "trading_symbol": o.trading_symbol,
            "quantity": o.quantity,
            "filled_quantity": o.filled_quantity,
            "status": o.status,
            "signal_candle_timestamp": o.signal_candle_timestamp,
            "signal_candle_close": o.signal_candle_close,
            "fill_price": o.fill_price,
            "charges": o.charges,
            "submitted_at": o.submitted_at.isoformat() if o.submitted_at else None,
            "executed_at": o.executed_at.isoformat() if o.executed_at else None,
            "rejection_reason": o.rejection_reason,
        }
        for o in rows
    ]


@app.get("/api/signals")
def api_signals(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(Signal).order_by(Signal.created_at.desc()).limit(200)).all()
    return [
        {
            "signal_id": s.signal_id,
            "strategy_version": s.strategy_version,
            "trading_symbol": s.trading_symbol,
            "option_type": s.option_type,
            "timeframe": s.timeframe,
            "candle_timestamp": s.candle_timestamp,
            "prev_rsi": s.prev_rsi,
            "curr_rsi": s.curr_rsi,
            "opposite_rsi": s.opposite_rsi,
            "decision": s.decision,
            "decision_explanation": s.decision_explanation,
        }
        for s in rows
    ]


@app.get("/api/settings")
def api_get_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
    if cfg is None:
        raise HTTPException(status_code=404, detail="Strategy configuration missing")
    return {
        "strategy_version": cfg.strategy_version,
        "paper_trading": cfg.paper_trading,
        "live_trading_enabled": cfg.live_trading_enabled,
        "master_kill_switch": cfg.master_kill_switch,
        "timeframe": cfg.timeframe,
        "min_acceptable_premium": cfg.min_acceptable_premium,
        "preferred_replacement_premium": cfg.preferred_replacement_premium,
        "lot_size": cfg.lot_size,
        "lots_per_trade": cfg.lots_per_trade,
        "max_daily_capital": cfg.max_daily_capital,
        "max_capital_per_trade": cfg.max_capital_per_trade,
        "max_open_positions": cfg.max_open_positions,
        "max_daily_loss": cfg.max_daily_loss,
        "brokerage_per_order": cfg.brokerage_per_order,
    }


@app.put("/api/settings")
def api_update_settings(req: SettingsUpdateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
    if cfg is None:
        raise HTTPException(status_code=404, detail="Strategy configuration missing")
    for field, val in req.model_dump(exclude_none=True).items():
        setattr(cfg, field, val)
    db.add(AuditLog(category="settings", action="update_settings", level="INFO", message="Updated strategy settings", details_json=req.model_dump(exclude_none=True)))
    db.commit()
    return api_get_settings(db)


@app.post("/api/settings/kill-switch")
def api_toggle_kill_switch(active: bool, db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
    if cfg is None:
        raise HTTPException(status_code=404, detail="Strategy configuration missing")
    cfg.master_kill_switch = active
    db.add(AuditLog(category="risk", action="kill_switch", level="WARNING" if active else "INFO", message=f"Master kill switch set to {active}"))
    db.commit()
    return {"master_kill_switch": cfg.master_kill_switch}


@app.get("/api/logs")
def api_system_logs(db: Session = Depends(get_db)) -> dict[str, Any]:
    audits = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(200)).all()
    return {
        "runtime_logs": list(log_buffer.records)[:200],
        "audit_logs": [
            {
                "id": a.id,
                "category": a.category,
                "action": a.action,
                "level": a.level,
                "message": a.message,
                "details": a.details_json,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audits
        ],
    }


# --- Indicator Settings & TradingView RSI Parity (Sections 4, 13, 14, 15) ---

class IndicatorSettingsUpdateRequest(BaseModel):
    chartprime_lookback: int | None = None
    chartprime_vol_len: int | None = None
    chartprime_box_width: float | None = None
    luxalgo_left_bars: int | None = None
    luxalgo_right_bars: int | None = None
    luxalgo_volume_thresh: float | None = None
    luxalgo_show_breaks: bool | None = None
    toggles_json: dict[str, Any] | None = None


class RsiParityRequest(BaseModel):
    instrument_key: str | None = None
    timeframe: str = "1m"
    closes: list[float] | None = None
    timestamps: list[str] | None = None
    tradingview_values: list[float | None] | None = None


@app.get("/api/indicators/settings")
def api_get_indicator_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(IndicatorSetting).where(IndicatorSetting.name == "default"))
    if cfg is None:
        raise HTTPException(status_code=404, detail="Indicator settings missing")
    return {
        "chartprime_lookback": cfg.chartprime_lookback,
        "chartprime_vol_len": cfg.chartprime_vol_len,
        "chartprime_box_width": cfg.chartprime_box_width,
        "luxalgo_left_bars": cfg.luxalgo_left_bars,
        "luxalgo_right_bars": cfg.luxalgo_right_bars,
        "luxalgo_volume_thresh": cfg.luxalgo_volume_thresh,
        "luxalgo_show_breaks": cfg.luxalgo_show_breaks,
        "toggles_json": cfg.toggles_json,
        "licenses": {
            "chartprime": "Support and Resistance (High Volume Boxes) [ChartPrime] — MPL 2.0",
            "luxalgo": "Support and Resistance Levels with Breaks [LuxAlgo] — CC BY-NC-SA 4.0 (Non-Commercial / ShareAlike; commercial distribution requires separate permission/license review)",
        },
    }


@app.put("/api/indicators/settings")
def api_update_indicator_settings(req: IndicatorSettingsUpdateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = db.scalar(select(IndicatorSetting).where(IndicatorSetting.name == "default"))
    if cfg is None:
        raise HTTPException(status_code=404, detail="Indicator settings missing")
    for field, val in req.model_dump(exclude_none=True).items():
        setattr(cfg, field, val)
    db.add(AuditLog(category="indicators", action="update_indicator_settings", level="INFO", message="Updated ChartPrime/LuxAlgo indicator settings", details_json=req.model_dump(exclude_none=True)))
    db.commit()
    return api_get_indicator_settings(db)


@app.post("/api/rsi/parity-validate")
def api_rsi_parity_validate(req: RsiParityRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    if req.closes is not None:
        ts = req.timestamps or [str(i) for i in range(len(req.closes))]
        return validate_tradingview_rsi_parity(ts, req.closes, tradingview_values=req.tradingview_values)

    key = req.instrument_key or UNDERLYING_KEY
    model = HistoricalCandle if req.timeframe == "1m" else GeneratedFiveMinCandle
    rows = db.execute(
        select(model.timestamp, model.close)
        .where(model.instrument_key == key)
        .order_by(model.epoch_sec.asc())
        .limit(2000)
    ).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"No {req.timeframe} candles found for {key}")
    return validate_tradingview_rsi_parity([r[0] for r in rows], [float(r[1]) for r in rows])


# --- Custom Pine Script Backtester (Section 20) ---

class PineCompileRequest(BaseModel):
    source_text: str


class PineSaveRequest(BaseModel):
    name: str
    source_text: str
    description: str = ""
    script_id: str | None = None


class PineBacktestRequest(BaseModel):
    script_name: str = "Custom Pine Script"
    script_id: str | None = None
    source_text: str
    instrument_type: str = "PE"  # NIFTY | CE | PE
    expiry: str | None = None
    strike_price: float | None = None
    start_date: str
    end_date: str
    timeframe_mode: str = "both"  # 1m | 5m | both
    user_inputs: dict[str, Any] = Field(default_factory=dict)
    execution_settings: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/pine/compatibility")
def api_pine_compatibility() -> dict[str, Any]:
    return COMPATIBILITY_MATRIX


@app.post("/api/pine/compile")
def api_pine_compile(req: PineCompileRequest) -> dict[str, Any]:
    compiled = compile_pine_script(req.source_text)
    return {
        "compiled_ok": compiled.compiled_ok,
        "pine_version": compiled.pine_version,
        "script_type": compiled.script_type,
        "title": compiled.title,
        "inputs": compiled.inputs,
        "signal_outputs": compiled.signal_outputs,
        "strategy_meta": compiled.strategy_meta,
        "diagnostics": [d.to_dict() for d in compiled.diagnostics],
    }


@app.get("/api/pine/scripts")
def api_pine_list_scripts(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    scripts = db.scalars(select(CustomPineScript).order_by(CustomPineScript.updated_at.desc())).all()
    out = []
    for s in scripts:
        ver = db.scalar(select(CustomScriptVersion).where(CustomScriptVersion.version_id == s.latest_version_id)) if s.latest_version_id else None
        out.append(
            {
                "script_id": s.script_id,
                "name": s.name,
                "pine_version": s.pine_version,
                "script_type": s.script_type,
                "description": s.description,
                "latest_version_id": s.latest_version_id,
                "source_text": ver.source_text if ver else "",
                "inputs": ver.parsed_inputs_json if ver else [],
                "signal_outputs": ver.signal_outputs_json if ver else [],
                "compiled_ok": ver.compiled_ok if ver else True,
            }
        )
    return out


@app.post("/api/pine/scripts")
def api_pine_save_script(req: PineSaveRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    return save_custom_script(db, name=req.name, source_text=req.source_text, description=req.description, script_id=req.script_id)


@app.post("/api/pine/backtest")
def api_pine_backtest(req: PineBacktestRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return run_custom_pine_backtest(
            db=db,
            source_text=req.source_text,
            instrument_type=req.instrument_type,
            start_date=req.start_date,
            end_date=req.end_date,
            expiry=req.expiry,
            strike_price=req.strike_price,
            timeframe_mode=req.timeframe_mode,
            script_name=req.script_name,
            script_id=req.script_id,
            user_inputs=req.user_inputs,
            execution_settings=req.execution_settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pine/export-csv")
def api_pine_export_csv(req: PineBacktestRequest, db: Session = Depends(get_db)) -> PlainTextResponse:
    res = api_pine_backtest(req, db)
    csv_text = export_custom_backtest_csv(res)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=custom_pine_{req.instrument_type}_{req.start_date}.csv"},
    )


@app.get("/api/pine/runs")
def api_pine_runs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    runs = db.scalars(select(CustomScriptRun).order_by(CustomScriptRun.created_at.desc()).limit(30)).all()
    return [
        {
            "run_id": r.run_id,
            "script_id": r.script_id,
            "version_id": r.version_id,
            "instrument_type": r.instrument_type,
            "trading_symbol": r.trading_symbol,
            "strike_price": r.strike_price,
            "expiry": r.expiry,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "timeframe_mode": r.timeframe_mode,
            "source_data_version": r.source_data_version,
            "summary": r.summary_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in runs
    ]


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket) -> None:
    await runtime.ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        runtime.ws_manager.disconnect(ws)
    except Exception:
        runtime.ws_manager.disconnect(ws)


_dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _dist_dir.exists():
    app.mount("/", StaticFiles(directory=str(_dist_dir), html=True), name="frontend")
