"""
Single-Instrument Custom Pine Script Backtester & Persistence Service (Section 20).
Completely isolated from the built-in RSI strategy and live order execution.
"""
from __future__ import annotations

import csv
import hashlib
import io
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.engine import resolve_historical_contract
from app.config import UNDERLYING_KEY, UNDERLYING_SYMBOL
from app.db.models import (
    CustomPineScript,
    CustomScriptDiagnostic,
    CustomScriptInput,
    CustomScriptRun,
    CustomScriptTrade,
    CustomScriptVersion,
    GeneratedFiveMinCandle,
    HistoricalCandle,
)
from app.pine_engine.parser import compile_pine_script
from app.pine_engine.runtime import PineRuntimeError, execute_pine_on_candles


def save_custom_script(
    db: Session,
    name: str,
    source_text: str,
    description: str = "",
    script_id: str | None = None,
) -> dict[str, Any]:
    compiled = compile_pine_script(source_text)
    content_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()[:16]

    script_obj: CustomPineScript | None = None
    if script_id:
        script_obj = db.scalar(select(CustomPineScript).where(CustomPineScript.script_id == script_id))

    if script_obj is None:
        script_id = f"pine_{uuid.uuid4().hex[:10]}"
        script_obj = CustomPineScript(
            script_id=script_id,
            name=name or compiled.title,
            pine_version=compiled.pine_version,
            script_type=compiled.script_type,
            description=description,
        )
        db.add(script_obj)
        db.flush()
        next_ver_num = 1
    else:
        existing_vers = db.scalars(
            select(CustomScriptVersion).where(CustomScriptVersion.script_id == script_obj.script_id)
        ).all()
        next_ver_num = len(existing_vers) + 1
        script_obj.name = name or script_obj.name
        script_obj.pine_version = compiled.pine_version
        script_obj.script_type = compiled.script_type
        if description:
            script_obj.description = description

    version_id = f"pver_{uuid.uuid4().hex[:10]}"
    ver_obj = CustomScriptVersion(
        version_id=version_id,
        script_id=script_obj.script_id,
        version_number=next_ver_num,
        content_hash=content_hash,
        pine_version=compiled.pine_version,
        script_type=compiled.script_type,
        source_text=source_text,
        parsed_inputs_json=compiled.inputs,
        signal_outputs_json=compiled.signal_outputs,
        diagnostics_json=[d.to_dict() for d in compiled.diagnostics],
        compiled_ok=compiled.compiled_ok,
    )
    db.add(ver_obj)
    script_obj.latest_version_id = version_id
    db.commit()

    return {
        "script_id": script_obj.script_id,
        "version_id": version_id,
        "version_number": next_ver_num,
        "content_hash": content_hash,
        "name": script_obj.name,
        "pine_version": compiled.pine_version,
        "script_type": compiled.script_type,
        "title": compiled.title,
        "inputs": compiled.inputs,
        "signal_outputs": compiled.signal_outputs,
        "diagnostics": [d.to_dict() for d in compiled.diagnostics],
        "compiled_ok": compiled.compiled_ok,
    }


def _load_single_instrument_candles(
    db: Session,
    instrument_key: str,
    start_date: str,
    end_date: str,
    timeframe: str,
) -> tuple[list[dict[str, Any]], str]:
    """Load chronological candles up to end_date (warm-up before start_date included, NO future candles after end_date)."""
    model = HistoricalCandle if timeframe == "1m" else GeneratedFiveMinCandle
    rows = db.execute(
        select(
            model.timestamp,
            model.epoch_sec,
            model.trading_date,
            model.open,
            model.high,
            model.low,
            model.close,
            model.volume,
            model.oi,
            model.source_version,
            *([model.is_complete] if timeframe == "5m" else []),
        )
        .where(model.instrument_key == instrument_key)
        .where(model.trading_date <= end_date)
        .order_by(model.epoch_sec.asc())
    ).all()

    if not rows:
        return [], "unknown"

    src_ver = str(rows[-1][9])
    candles: list[dict[str, Any]] = []
    for r in rows:
        # Exclude incomplete 5m intervals from confirmed execution by default
        if timeframe == "5m" and not bool(r[10]):
            continue
        candles.append(
            {
                "timestamp": r[0],
                "epoch_sec": int(r[1]),
                "trading_date": r[2],
                "open": float(r[3]),
                "high": float(r[4]),
                "low": float(r[5]),
                "close": float(r[6]),
                "volume": float(r[7]),
                "oi": float(r[8]) if r[8] is not None else None,
            }
        )
    return candles, src_ver


def _compute_custom_summary(trades: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [t for t in trades if not t.get("unresolved")]
    unresolved = len([t for t in trades if t.get("unresolved")])
    if not completed:
        return {
            "total_trades": 0,
            "unresolved_trades": unresolved,
            "winning_trades": 0,
            "losing_trades": 0,
            "win_rate": 0.0,
            "total_points": 0.0,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
            "net_pnl": 0.0,
            "total_charges": round(sum(float(t.get("charges") or 0.0) for t in trades), 2),
            "average_profit": 0.0,
            "average_loss": 0.0,
            "max_drawdown": 0.0,
            "longest_winning_streak": 0,
            "longest_losing_streak": 0,
            "average_holding_minutes": 0.0,
        }

    wins = [t for t in completed if (t["net_pnl"] or 0.0) > 0]
    losses = [t for t in completed if (t["net_pnl"] or 0.0) <= 0]
    gross_profit = sum(t["gross_pnl"] for t in completed if (t["gross_pnl"] or 0.0) > 0)
    gross_loss = sum(t["gross_pnl"] for t in completed if (t["gross_pnl"] or 0.0) < 0)
    net_pnl = sum(t["net_pnl"] or 0.0 for t in completed)
    total_charges = sum(float(t.get("charges") or 0.0) for t in trades)
    total_points = sum(t["points"] or 0.0 for t in completed)
    avg_hold = sum(float(t.get("holding_minutes") or 0.0) for t in completed) / len(completed)

    eq = peak = max_dd = 0.0
    ws = ls = max_ws = max_ls = 0
    for t in completed:
        p = float(t["net_pnl"] or 0.0)
        eq += p
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
        if p > 0:
            ws += 1
            ls = 0
            max_ws = max(max_ws, ws)
        else:
            ls += 1
            ws = 0
            max_ls = max(max_ls, ls)

    return {
        "total_trades": len(completed),
        "unresolved_trades": unresolved,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate": round((len(wins) / len(completed)) * 100.0, 2),
        "total_points": round(total_points, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "net_pnl": round(net_pnl, 2),
        "total_charges": round(total_charges, 2),
        "average_profit": round(sum(t["net_pnl"] for t in wins) / len(wins), 2) if wins else 0.0,
        "average_loss": round(sum(t["net_pnl"] for t in losses) / len(losses), 2) if losses else 0.0,
        "max_drawdown": round(max_dd, 2),
        "longest_winning_streak": max_ws,
        "longest_losing_streak": max_ls,
        "average_holding_minutes": round(avg_hold, 2),
    }


def run_custom_pine_backtest(
    db: Session,
    source_text: str,
    instrument_type: str,  # NIFTY | CE | PE
    start_date: str,
    end_date: str,
    expiry: str | None = None,
    strike_price: float | None = None,
    timeframe_mode: str = "both",  # 1m | 5m | both
    script_name: str = "Custom Script",
    script_id: str | None = None,
    user_inputs: dict[str, Any] | None = None,
    execution_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a custom Pine Script independently on ONE selected instrument (NIFTY Spot, CE, or PE)."""
    saved = save_custom_script(db, name=script_name, source_text=source_text, script_id=script_id)
    compiled = compile_pine_script(source_text)
    run_id = f"crun_{uuid.uuid4().hex[:10]}"

    if user_inputs:
        db.add(CustomScriptInput(script_id=saved["script_id"], version_id=saved["version_id"], inputs_json=user_inputs))

    # Resolve single target instrument
    inst_type_u = instrument_type.upper()
    if inst_type_u == "NIFTY":
        inst_meta = {
            "instrument_key": UNDERLYING_KEY,
            "trading_symbol": UNDERLYING_SYMBOL,
            "instrument_type": "NIFTY",
            "option_type": "NIFTY",
            "strike_price": None,
            "expiry": None,
            "lot_size": 75,
        }
    elif inst_type_u in {"CE", "PE"}:
        if not expiry or strike_price is None:
            raise ValueError(f"Expiry and strike_price are required when testing {inst_type_u}")
        inst_obj = resolve_historical_contract(db, start_date, expiry, float(strike_price), inst_type_u)
        if inst_obj is None:
            # Also try resolving within end_date if start_date had missing mapping
            inst_obj = resolve_historical_contract(db, end_date, expiry, float(strike_price), inst_type_u)
        if inst_obj is None:
            return {
                "run_id": run_id,
                "script": saved,
                "instrument": {
                    "instrument_type": inst_type_u,
                    "strike_price": strike_price,
                    "expiry": expiry,
                },
                "ordered_timeframes": ["1m", "5m"] if timeframe_mode == "both" else [timeframe_mode],
                "sections": {},
                "no_trade_banner": "NO TRADE – The custom script did not generate a qualifying entry on the selected instrument and date.",
                "error": f"No verified historical contract found for {inst_type_u} strike {strike_price} expiry {expiry}",
            }
        inst_meta = {
            "instrument_key": inst_obj.instrument_key,
            "trading_symbol": inst_obj.trading_symbol,
            "instrument_type": inst_type_u,
            "option_type": inst_type_u,
            "strike_price": float(strike_price),
            "expiry": expiry,
            "lot_size": inst_obj.lot_size or 75,
        }
    else:
        raise ValueError(f"Invalid instrument_type: {instrument_type}")

    timeframes = ["1m", "5m"] if timeframe_mode == "both" else [timeframe_mode]
    sections: dict[str, Any] = {}
    all_trades_db: list[CustomScriptTrade] = []
    all_diags: list[dict[str, Any]] = [d.to_dict() for d in compiled.diagnostics]
    source_data_version = "unknown"

    for tf in timeframes:
        all_candles, ver = _load_single_instrument_candles(db, inst_meta["instrument_key"], start_date, end_date, tf)
        if ver != "unknown":
            source_data_version = ver

        if not all_candles:
            sections[tf] = {
                "timeframe": tf,
                "candles": [],
                "plots": [],
                "markers": [],
                "trades": [],
                "summary": _compute_custom_summary([]),
                "execution_assumptions": {},
                "no_trade_banner": "NO TRADE – The custom script did not generate a qualifying entry on the selected instrument and date.",
                "no_trade_reason": "Required source candles were missing",
                "diagnostics": all_diags,
            }
            continue

        try:
            first_test_bar = next(
                (bar for bar in all_candles if bar["trading_date"] >= start_date),
                None,
            )
            if first_test_bar is None:
                exec_out = {
                    "trades": [],
                    "bars": [],
                    "plots": [],
                    "markers": [],
                    "diagnostics": all_diags,
                    "execution_assumptions": {},
                    "no_trade_reason": "No source candles exist inside the requested date range",
                }
            else:
                exec_out = execute_pine_on_candles(
                    compiled=compiled,
                    candles=all_candles,
                    user_inputs=user_inputs,
                    instrument_meta=inst_meta,
                    execution_settings=execution_settings,
                    trade_start_epoch=int(first_test_bar["epoch_sec"]),
                )
        except PineRuntimeError as exc:
            err_diag = {"severity": "error", "line": 1, "column": 1, "message": str(exc)}
            all_diags.append(err_diag)
            sections[tf] = {
                "timeframe": tf,
                "candles": [],
                "plots": [],
                "markers": [],
                "trades": [],
                "summary": _compute_custom_summary([]),
                "execution_assumptions": {},
                "no_trade_banner": "NO TRADE – The custom script did not generate a qualifying entry on the selected instrument and date.",
                "no_trade_reason": str(exc),
                "diagnostics": all_diags,
            }
            continue

        # Filter visible bars & trades to [start_date, end_date]
        tf_trades = [t for t in exec_out["trades"] if start_date <= t["entry_date"] <= end_date]
        for idx, t in enumerate(tf_trades, start=1):
            t["trade_number"] = idx
            all_trades_db.append(
                CustomScriptTrade(
                    run_id=run_id,
                    timeframe=tf,
                    trade_number=idx,
                    instrument_key=inst_meta["instrument_key"],
                    trading_symbol=inst_meta["trading_symbol"],
                    option_type=inst_meta["option_type"],
                    strike_price=inst_meta["strike_price"],
                    expiry=inst_meta["expiry"],
                    entry_date=t["entry_date"],
                    entry_time=t["entry_time"],
                    entry_signal_candle=t["entry_signal_candle"],
                    entry_order_time=t["entry_order_time"],
                    entry_fill_time=t["entry_fill_time"],
                    entry_price=t["entry_price"],
                    exit_date=t["exit_date"],
                    exit_time=t["exit_time"],
                    exit_signal_candle=t["exit_signal_candle"],
                    exit_order_time=t["exit_order_time"],
                    exit_fill_time=t["exit_fill_time"],
                    exit_price=t["exit_price"],
                    quantity=t["quantity"],
                    points=t["points"],
                    gross_pnl=t["gross_pnl"],
                    charges=t["charges"],
                    net_pnl=t["net_pnl"],
                    holding_bars=t["holding_bars"],
                    holding_minutes=t["holding_minutes"],
                    entry_reason=t["entry_reason"],
                    exit_reason=t["exit_reason"],
                    unresolved=t["unresolved"],
                )
            )

        visible_bars = [b for b in exec_out["bars"] if start_date <= b["timestamp"][:10] <= end_date]
        start_epoch = visible_bars[0]["epoch_sec"] if visible_bars else 0
        end_epoch = visible_bars[-1]["epoch_sec"] if visible_bars else 0
        visible_plots = [
            {
                "name": p["name"],
                "data": [pt for pt in p["data"] if start_epoch <= pt["epoch_sec"] <= end_epoch],
            }
            for p in exec_out["plots"]
        ]
        visible_markers = [m for m in exec_out["markers"] if start_epoch <= m["epoch_sec"] <= end_epoch]

        summary = _compute_custom_summary(tf_trades)
        no_trade_banner = (
            "NO TRADE – The custom script did not generate a qualifying entry on the selected instrument and date."
            if not tf_trades
            else None
        )
        no_trade_reason = exec_out.get("no_trade_reason") if not tf_trades else None

        sections[tf] = {
            "timeframe": tf,
            "candles": visible_bars,
            "plots": visible_plots,
            "markers": visible_markers,
            "trades": tf_trades,
            "summary": summary,
            "execution_assumptions": exec_out["execution_assumptions"],
            "no_trade_banner": no_trade_banner,
            "no_trade_reason": no_trade_reason,
            "diagnostics": exec_out["diagnostics"],
        }

    run_obj = CustomScriptRun(
        run_id=run_id,
        script_id=saved["script_id"],
        version_id=saved["version_id"],
        instrument_type=inst_meta["instrument_type"],
        instrument_key=inst_meta["instrument_key"],
        trading_symbol=inst_meta["trading_symbol"],
        strike_price=inst_meta["strike_price"],
        expiry=inst_meta["expiry"],
        start_date=start_date,
        end_date=end_date,
        timeframe_mode=timeframe_mode,
        source_data_version=source_data_version,
        inputs_json=user_inputs or {},
        execution_settings_json=execution_settings or {},
        summary_json={tf: sections[tf]["summary"] for tf in timeframes},
        diagnostics_json=all_diags,
    )
    db.add(run_obj)
    db.flush()
    for d in all_diags:
        db.add(
            CustomScriptDiagnostic(
                run_id=run_id,
                severity=d["severity"],
                line=d.get("line"),
                column=d.get("column"),
                message=d["message"],
            )
        )
    db.add_all(all_trades_db)
    db.commit()

    return {
        "run_id": run_id,
        "script": saved,
        "instrument": inst_meta,
        "start_date": start_date,
        "end_date": end_date,
        "timeframe_mode": timeframe_mode,
        "source_data_version": source_data_version,
        "ordered_timeframes": timeframes,
        "sections": sections,
    }


def export_custom_backtest_csv(payload: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "run_id", "script_name", "timeframe", "trade_number", "instrument_key", "trading_symbol",
            "option_type", "strike_price", "expiry", "entry_date", "entry_time", "entry_signal_candle",
            "entry_order_time", "entry_fill_time", "entry_price", "exit_date", "exit_time",
            "exit_signal_candle", "exit_order_time", "exit_fill_time", "exit_price", "quantity",
            "points", "gross_pnl", "charges", "net_pnl", "holding_minutes", "entry_reason", "exit_reason", "unresolved",
        ]
    )
    s_name = payload.get("script", {}).get("name", "Custom Script")
    for tf in payload.get("ordered_timeframes", []):
        for t in payload.get("sections", {}).get(tf, {}).get("trades", []):
            writer.writerow(
                [
                    payload["run_id"], s_name, tf, t["trade_number"], t["instrument_key"], t["trading_symbol"],
                    t["option_type"], t["strike_price"] or "", t["expiry"] or "", t["entry_date"], t["entry_time"],
                    t["entry_signal_candle"], t["entry_order_time"], t["entry_fill_time"], t["entry_price"],
                    t["exit_date"] or "", t["exit_time"] or "", t["exit_signal_candle"] or "",
                    t["exit_order_time"] or "", t["exit_fill_time"] or "",
                    t["exit_price"] if t["exit_price"] is not None else "",
                    t["quantity"], t["points"] if t["points"] is not None else "",
                    t["gross_pnl"] if t["gross_pnl"] is not None else "",
                    t["charges"], t["net_pnl"] if t["net_pnl"] is not None else "",
                    t["holding_minutes"] if t["holding_minutes"] is not None else "",
                    t["entry_reason"], t["exit_reason"], t["unresolved"],
                ]
            )
    return buf.getvalue()
