"""
Deterministic Historical Backtest Engine & Manual Verification Builder (Sections 12, 13, 15, 17).
"""
from __future__ import annotations

import csv
from collections import defaultdict
import io
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import STRATEGY_VERSION, UNDERLYING_KEY
from app.db.models import (
    BacktestResult,
    BacktestRun,
    GeneratedFiveMinCandle,
    HistoricalCandle,
    HistoricalExpiry,
    IndicatorSetting,
    Instrument,
)
from app.indicators.chartprime import compute_chartprime_high_volume_boxes
from app.indicators.luxalgo import compute_luxalgo_sr_with_breaks
from app.indicators.rsi import calculate_wilder_rsi
from app.strategy.rsi_strategy import evaluate_entry, evaluate_exit


@dataclass
class CandleRow:
    timestamp: str
    epoch_sec: int
    trading_date: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    oi: float | None
    is_complete: bool = True
    incomplete_reason: str | None = None
    source_version: str = "unknown"


def _calculate_rsi_series(rows: list[Any], timeframe: str) -> tuple[list[float | None], list[float | None]]:
    """Calculate RSI and previous RSI; incomplete generated 5m bars are not indicator samples."""
    complete_indices = [
        index for index, row in enumerate(rows)
        if timeframe != "5m" or bool(row[10])
    ]
    valid_closes = [float(rows[index][6]) for index in complete_indices]
    valid_rsi = calculate_wilder_rsi(valid_closes, period=14)

    rsi_by_index: list[float | None] = [None] * len(rows)
    prev_rsi_by_index: list[float | None] = [None] * len(rows)
    for position, row_index in enumerate(complete_indices):
        rsi_by_index[row_index] = valid_rsi[position]
        prev_rsi_by_index[row_index] = valid_rsi[position - 1] if position > 0 else None
    return rsi_by_index, prev_rsi_by_index


def _load_candle_series_with_warmup(
    db: Session,
    instrument_key: str,
    trade_date: str,
    timeframe: str,
    ind_cfg: IndicatorSetting | None = None,
    include_overlays: bool = True,
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """
    Load candles up to and including `trade_date` (strictly NO future candles after `trade_date`),
    compute Wilder's RSI(14) + ChartPrime + LuxAlgo overlays across the full warm-up series,
    and return (day_candles, source_version, overlays_for_trade_date).
    """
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
            *(
                [model.is_complete, model.incomplete_reason]
                if timeframe == "5m"
                else []
            ),
        )
        .where(model.instrument_key == instrument_key)
        .where(model.trading_date <= trade_date)
        .order_by(model.epoch_sec.asc())
    ).all()

    empty_overlays: dict[str, Any] = {
        "chartprime": {"attribution": "ChartPrime — MPL 2.0", "boxes": [], "markers": [], "events": []},
        "luxalgo": {"attribution": "LuxAlgo — CC BY-NC-SA 4.0", "resistance_segments": [], "support_segments": [], "markers": [], "events": []},
    }
    if not rows:
        return [], "unknown", empty_overlays

    rsi_series, prev_rsi_series = _calculate_rsi_series(rows, timeframe)
    src_ver = str(rows[-1][9])

    if include_overlays:
        full_candles = [
            {
                "timestamp": r[0],
                "epoch_sec": int(r[1]),
                "trading_date": r[2],
                "open": float(r[3]),
                "high": float(r[4]),
                "low": float(r[5]),
                "close": float(r[6]),
                "volume": float(r[7]),
            }
            for r in rows
        ]
        cp = compute_chartprime_high_volume_boxes(
            full_candles,
            lookback_period=ind_cfg.chartprime_lookback if ind_cfg else 20,
            vol_len=ind_cfg.chartprime_vol_len if ind_cfg else 2,
            box_width_mult=ind_cfg.chartprime_box_width if ind_cfg else 1.0,
        )
        lux = compute_luxalgo_sr_with_breaks(
            full_candles,
            left_bars=ind_cfg.luxalgo_left_bars if ind_cfg else 15,
            right_bars=ind_cfg.luxalgo_right_bars if ind_cfg else 15,
            volume_thresh=ind_cfg.luxalgo_volume_thresh if ind_cfg else 20.0,
            show_breaks=ind_cfg.luxalgo_show_breaks if ind_cfg else True,
        )
        cp_bars, lux_bars = cp["bars"], lux["bars"]
    else:
        cp = {
            "bars": [{"delta_volume": 0.0, "support_level": None, "resistance_level": None} for _ in rows],
            "boxes": [], "markers": [], "events": [], "attribution": None,
        }
        lux = {
            "bars": [{"support": None, "resistance": None, "osc": None} for _ in rows],
            "resistance_segments": [], "support_segments": [], "markers": [], "events": [], "attribution": None,
        }
        cp_bars, lux_bars = cp["bars"], lux["bars"]

    day_candles: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        if r[2] != trade_date:
            continue
        is_complete = bool(r[10]) if timeframe == "5m" else True
        incomplete_reason = r[11] if timeframe == "5m" else None
        curr_rsi = rsi_series[idx]
        prev_rsi = prev_rsi_series[idx]
        o, h, low, c = float(r[3]), float(r[4]), float(r[5]), float(r[6])
        color = "green" if c > o else ("red" if c < o else "doji")
        cp_b = cp_bars[idx]
        lux_b = lux_bars[idx]
        day_candles.append(
            {
                "timestamp": r[0],
                "epoch_sec": int(r[1]),
                "trading_date": r[2],
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": float(r[7]),
                "oi": float(r[8]) if r[8] is not None else None,
                "is_complete": is_complete,
                "incomplete_reason": incomplete_reason,
                "rsi": curr_rsi,
                "prev_rsi": prev_rsi,
                "candle_color": color,
                "cp_delta_vol": cp_b["delta_volume"],
                "cp_support": cp_b["support_level"],
                "cp_resistance": cp_b["resistance_level"],
                "lux_support": lux_b["support"],
                "lux_resistance": lux_b["resistance"],
                "lux_osc": lux_b["osc"],
            }
        )

    if not day_candles:
        return [], src_ver, empty_overlays

    day_start = day_candles[0]["epoch_sec"]
    day_end = day_candles[-1]["epoch_sec"]

    overlays = {
        "chartprime": {
            "attribution": cp.get("attribution"),
            "boxes": [b for b in cp["boxes"] if b["right_epoch"] >= day_start and b["confirm_epoch"] <= day_end],
            "markers": [m for m in cp["markers"] if day_start <= m["epoch_sec"] <= day_end],
            "events": [e for e in cp["events"] if e["confirm_timestamp"][:10] == trade_date],
        },
        "luxalgo": {
            "attribution": lux.get("attribution"),
            "resistance_segments": [
                [pt for pt in seg if day_start <= pt["epoch_sec"] <= day_end]
                for seg in lux["resistance_segments"]
            ],
            "support_segments": [
                [pt for pt in seg if day_start <= pt["epoch_sec"] <= day_end]
                for seg in lux["support_segments"]
            ],
            "markers": [m for m in lux["markers"] if day_start <= m["epoch_sec"] <= day_end],
            "events": [e for e in lux["events"] if e["confirm_timestamp"][:10] == trade_date],
        },
    }
    overlays["luxalgo"]["resistance_segments"] = [s for s in overlays["luxalgo"]["resistance_segments"] if s]
    overlays["luxalgo"]["support_segments"] = [s for s in overlays["luxalgo"]["support_segments"] if s]
    return day_candles, src_ver, overlays


def resolve_historical_contract(
    db: Session,
    trade_date: str,
    expiry: str,
    strike_price: float,
    option_type: str,
) -> Instrument | None:
    """
    Exact historical contract mapping (Section 12.2):
    Never guesses nearest expiry or reuses today's mapping.
    Verifies expiry exists in HistoricalExpiry or Instrument/HistoricalCandle for that exact expiry.
    """
    exp_verified = db.scalar(select(HistoricalExpiry).where(HistoricalExpiry.expiry_date == expiry))
    inst = db.scalar(
        select(Instrument)
        .where(Instrument.expiry == expiry)
        .where(Instrument.strike_price == float(strike_price))
        .where(Instrument.option_type == option_type.upper())
        .where(Instrument.trading_symbol.like("NIFTY %"))
    )
    if inst is not None and (exp_verified is not None or inst.verified):
        return inst

    # Fallback: check if HistoricalCandle has exact records for (trade_date, expiry, strike, option_type)
    candle_row = db.execute(
        select(
            HistoricalCandle.instrument_key,
            HistoricalCandle.trading_symbol,
            HistoricalCandle.lot_size,
        )
        .where(HistoricalCandle.trading_date == trade_date)
        .where(HistoricalCandle.expiry == expiry)
        .where(HistoricalCandle.strike_price == float(strike_price))
        .where(HistoricalCandle.option_type == option_type.upper())
        .where(HistoricalCandle.trading_symbol.like("NIFTY %"))
        .limit(1)
    ).first()
    if candle_row is None:
        return None
    return Instrument(
        instrument_key=candle_row[0],
        trading_symbol=candle_row[1],
        instrument_type=option_type.upper(),
        strike_price=float(strike_price),
        option_type=option_type.upper(),
        expiry=expiry,
        lot_size=int(candle_row[2] or 75),
        verified=True,
    )


def _compute_summary_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [t for t in trades if not t.get("unresolved")]
    total_trades = len(completed)
    if total_trades == 0:
        return {
            "total_trades": 0,
            "unresolved_trades": len([t for t in trades if t.get("unresolved")]),
            "winning_trades": 0,
            "losing_trades": 0,
            "win_rate": 0.0,
            "total_points": 0.0,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
            "net_pnl": 0.0,
            "average_profit": 0.0,
            "average_loss": 0.0,
            "max_drawdown": 0.0,
            "longest_winning_streak": 0,
            "longest_losing_streak": 0,
        }

    wins = [t for t in completed if (t["net_pnl"] or 0.0) > 0]
    losses = [t for t in completed if (t["net_pnl"] or 0.0) <= 0]
    gross_profit = sum(t["gross_pnl"] for t in completed if (t["gross_pnl"] or 0.0) > 0)
    gross_loss = sum(t["gross_pnl"] for t in completed if (t["gross_pnl"] or 0.0) < 0)
    net_pnl = sum(t["net_pnl"] or 0.0 for t in completed)
    total_points = sum(t["points"] or 0.0 for t in completed)

    # Evaluate realized P&L in exit-time order, not entry-time order.
    # Trades that close on the same candle are combined for drawdown so the
    # arbitrary order of simultaneous CE/PE exits cannot distort peak-to-trough risk.
    def _exit_order_key(trade: dict[str, Any]) -> tuple[int, Any, int, str, float]:
        exit_epoch = trade.get("exit_epoch")
        if exit_epoch is not None:
            primary: tuple[int, Any] = (0, float(exit_epoch))
        else:
            primary = (1, str(trade.get("exit_timestamp") or trade.get("entry_timestamp") or ""))
        return (
            primary[0],
            primary[1],
            int(trade.get("entry_epoch") or 0),
            str(trade.get("option_type") or ""),
            float(trade.get("strike_price") or 0.0),
        )

    chronological_completed = sorted(completed, key=_exit_order_key)
    realized_by_exit: dict[tuple[int, Any], float] = defaultdict(float)
    for trade in chronological_completed:
        exit_epoch = trade.get("exit_epoch")
        event_key = (
            (0, float(exit_epoch))
            if exit_epoch is not None
            else (1, str(trade.get("exit_timestamp") or trade.get("entry_timestamp") or ""))
        )
        realized_by_exit[event_key] += float(trade["net_pnl"] or 0.0)

    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for event_key in sorted(realized_by_exit):
        equity += realized_by_exit[event_key]
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    win_streak = 0
    loss_streak = 0
    max_win_streak = 0
    max_loss_streak = 0
    for trade in chronological_completed:
        pnl = float(trade["net_pnl"] or 0.0)
        if pnl > 0:
            win_streak += 1
            loss_streak = 0
            max_win_streak = max(max_win_streak, win_streak)
        else:
            loss_streak += 1
            win_streak = 0
            max_loss_streak = max(max_loss_streak, loss_streak)

    return {
        "total_trades": total_trades,
        "unresolved_trades": len([t for t in trades if t.get("unresolved")]),
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate": round((len(wins) / total_trades) * 100.0, 2),
        "total_points": round(total_points, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "net_pnl": round(net_pnl, 2),
        "average_profit": round(sum(t["net_pnl"] for t in wins) / len(wins), 2) if wins else 0.0,
        "average_loss": round(sum(t["net_pnl"] for t in losses) / len(losses), 2) if losses else 0.0,
        "max_drawdown": round(max_dd, 2),
        "longest_winning_streak": max_win_streak,
        "longest_losing_streak": max_loss_streak,
    }


def _run_single_leg_backtest(
    candles: list[dict[str, Any]],
    opp_rsi_by_epoch: dict[int, float | None],
    nifty_rsi_by_epoch: dict[int, tuple[float | None, float | None]],
    instrument: Instrument,
    trade_date: str,
    timeframe: str,
    quantity: int,
    charges_per_trade: float,
    allow_incomplete_5m: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """
    Execute confirmed-candle signals at the NEXT candle open.

    A signal is only known after its candle closes. Filling at that same close
    introduces look-ahead/optimistic execution. The next available chronological
    candle open is therefore the earliest executable price. Signals on the final
    candle remain unfilled and are reported as such, never fabricated.
    """
    if not candles:
        return [], [], "Required candles were missing"

    candles = sorted(candles, key=lambda item: int(item["epoch_sec"]))
    trades: list[dict[str, Any]] = []
    annotated: list[dict[str, Any]] = []
    open_trade: dict[str, Any] | None = None
    pending_entry: dict[str, Any] | None = None
    pending_exit: dict[str, Any] | None = None
    saw_cross_above_30 = False
    saw_red_on_cross = False
    saw_opp_above_60 = False
    saw_opp_missing = False
    saw_nifty_not_recovered = False

    for index, candle in enumerate(candles):
        epoch = int(candle["epoch_sec"])
        opp_rsi = opp_rsi_by_epoch.get(epoch)
        complete = bool(candle.get("is_complete", True)) or allow_incomplete_5m
        marker: str | None = None
        execution_note: str | None = None

        # Execute orders scheduled by the previous confirmed candle at this
        # candle's open. An exit takes precedence over any new entry on this bar.
        if pending_exit is not None and open_trade is not None:
            exit_price = float(candle["open"])
            points = exit_price - float(open_trade["entry_price"])
            gross = points * quantity
            net = gross - charges_per_trade
            trades.append({
                **open_trade,
                "exit_timestamp": candle["timestamp"],
                "exit_epoch": epoch,
                "exit_price": exit_price,
                "exit_rsi": pending_exit["signal_rsi"],
                "exit_signal_timestamp": pending_exit["signal_timestamp"],
                "exit_signal_price": pending_exit["signal_price"],
                "points": round(points, 4),
                "gross_pnl": round(gross, 2),
                "charges": round(charges_per_trade, 2),
                "net_pnl": round(net, 2),
                "exit_explanation": pending_exit["reason"],
                "unresolved": False,
            })
            open_trade = None
            pending_exit = None
            marker = "EXIT"
            execution_note = "Exit filled at next candle open"
        elif pending_entry is not None and open_trade is None:
            open_trade = {
                "trade_date": trade_date,
                "instrument_key": instrument.instrument_key,
                "trading_symbol": instrument.trading_symbol,
                "option_type": instrument.option_type,
                "strike_price": instrument.strike_price,
                "expiry": instrument.expiry,
                "timeframe": timeframe,
                "entry_timestamp": candle["timestamp"],
                "entry_epoch": epoch,
                "entry_price": float(candle["open"]),
                "entry_rsi": pending_entry["signal_rsi"],
                "entry_signal_timestamp": pending_entry["signal_timestamp"],
                "entry_signal_price": pending_entry["signal_price"],
                "quantity": quantity,
                "entry_explanation": pending_entry["reason"],
            }
            pending_entry = None
            marker = "ENTRY"
            execution_note = "Entry filled at next candle open"

        nifty_prev_rsi, nifty_curr_rsi = nifty_rsi_by_epoch.get(epoch, (None, None))
        entry_eval = evaluate_entry(
            prev_rsi=candle.get("prev_rsi"),
            curr_rsi=candle.get("rsi"),
            candle_open=float(candle["open"]),
            candle_close=float(candle["close"]),
            opposite_rsi=opp_rsi,
            is_candle_complete=complete,
            nifty_prev_rsi=nifty_prev_rsi,
            nifty_curr_rsi=nifty_curr_rsi,
            require_nifty_rsi=True,
        )
        exit_eval = evaluate_exit(
            prev_rsi=candle.get("prev_rsi"),
            curr_rsi=candle.get("rsi"),
            is_candle_complete=complete,
        )

        if entry_eval.cross_up_30:
            saw_cross_above_30 = True
            if "NIFTY spot RSI did not recover" in entry_eval.reason or "NIFTY spot RSI is missing" in entry_eval.reason:
                saw_nifty_not_recovered = True
            if not entry_eval.is_green:
                saw_red_on_cross = True
            elif entry_eval.opposite_missing:
                saw_opp_missing = True
            elif entry_eval.opposite_blocked:
                saw_opp_above_60 = True

        # A confirmed signal is queued for the next bar; never filled on its
        # own close. Avoid queuing while an entry/exit is already pending.
        # Evaluate the completed candle after applying any open fill. A newly
        # filled entry can legitimately trigger an exit on this candle's close,
        # and a position closed at this candle's open can signal a fresh entry.
        if open_trade is None and pending_entry is None and entry_eval.allowed:
            pending_entry = {
                "signal_timestamp": candle["timestamp"],
                "signal_price": float(candle["close"]),
                "signal_rsi": float(candle["rsi"]),
                "reason": entry_eval.reason,
            }
        elif open_trade is not None and pending_exit is None and exit_eval.condition_met:
            pending_exit = {
                "signal_timestamp": candle["timestamp"],
                "signal_price": float(candle["close"]),
                "signal_rsi": float(candle["rsi"]),
                "reason": exit_eval.reason,
            }

        annotated.append({
            **candle,
            "opposite_rsi": opp_rsi,
            "entry_satisfied": entry_eval.condition_met,
            "entry_allowed": entry_eval.allowed,
            "entry_reason": entry_eval.reason,
            "exit_satisfied": exit_eval.condition_met,
            "exit_reason": exit_eval.reason,
            "marker": marker,
            "execution_note": execution_note,
            "execution_price": float(candle["open"]) if marker in {"ENTRY", "EXIT"} else None,
            "entry_signal_pending": pending_entry is not None,
            "exit_signal_pending": pending_exit is not None,
        })

    # Never manufacture a fill after the final historical candle.
    if pending_entry is not None:
        trades.append({
            "trade_date": trade_date,
            "instrument_key": instrument.instrument_key,
            "trading_symbol": instrument.trading_symbol,
            "option_type": instrument.option_type,
            "strike_price": instrument.strike_price,
            "expiry": instrument.expiry,
            "timeframe": timeframe,
            "entry_timestamp": None,
            "entry_epoch": None,
            "entry_price": None,
            "entry_rsi": pending_entry["signal_rsi"],
            "entry_signal_timestamp": pending_entry["signal_timestamp"],
            "entry_signal_price": pending_entry["signal_price"],
            "quantity": quantity,
            "entry_explanation": pending_entry["reason"],
            "exit_timestamp": None,
            "exit_epoch": None,
            "exit_price": None,
            "exit_rsi": None,
            "points": None,
            "gross_pnl": None,
            "charges": 0.0,
            "net_pnl": None,
            "exit_explanation": "Entry signal occurred on the final candle; no next candle was available for execution",
            "unresolved": True,
            "unfilled_entry": True,
        })
    if open_trade is not None:
        trades.append({
            **open_trade,
            "exit_timestamp": None,
            "exit_epoch": None,
            "exit_price": None,
            "exit_rsi": None,
            "points": None,
            "gross_pnl": None,
            "charges": round(charges_per_trade / 2.0, 2),
            "net_pnl": None,
            "exit_explanation": (
                "Exit signal occurred on the final candle; no next candle was available for execution"
                if pending_exit
                else "No valid exit occurred before the end of available data"
            ),
            "unresolved": True,
        })

    no_trade_reason: str | None = None
    if not trades:
        opposite_option_type = "PE" if instrument.option_type == "CE" else "CE"
        if not saw_cross_above_30:
            no_trade_reason = "RSI never crossed above 30"
        elif saw_opp_above_60:
            no_trade_reason = "Opposite-option RSI was above 60"
        elif saw_opp_missing:
            no_trade_reason = f"Required {opposite_option_type} filter RSI was unavailable"
        elif saw_nifty_not_recovered:
            no_trade_reason = (
                f"NIFTY spot RSI did not recover above 30 on the same "
                f"{instrument.option_type} signal timestamp"
            )
        elif saw_red_on_cross:
            no_trade_reason = "RSI crossed above 30, but the candle was red"
        else:
            no_trade_reason = "Entry conditions were not satisfied on available complete candles"

    return trades, annotated, no_trade_reason


def run_backtest(
    db: Session,
    trade_date: str,
    expiry: str,
    ce_strikes: list[float],
    pe_strikes: list[float],
    timeframe_mode: str = "both",  # 1m | 5m | both
    lots: int = 1,
    charges_per_order: float = 20.0,
    allow_incomplete_5m: bool = False,
    persist: bool = True,
    include_overlays: bool = True,
) -> dict[str, Any]:
    """
    Run deterministic backtest for 1m, 5m, or both (with 1m first and 5m second).
    Returns charts, manual verification candle annotations, trades, no-trade reports, and stats.
    """
    timeframes = ["1m", "5m"] if timeframe_mode == "both" else [timeframe_mode]
    run_id = f"bt_{uuid.uuid4().hex[:12]}"
    sections: dict[str, Any] = {}
    all_db_results: list[BacktestResult] = []
    source_data_version = "unknown"

    # Determine pairing strategy for opposite option RSI
    single_ce_selected = len(ce_strikes) == 1
    single_pe_selected = len(pe_strikes) == 1

    ind_cfg = db.scalar(select(IndicatorSetting).where(IndicatorSetting.name == "default"))

    for tf in timeframes:
        nifty_candles, nifty_ver, nifty_overlays = _load_candle_series_with_warmup(
            db, UNDERLYING_KEY, trade_date, tf, ind_cfg=ind_cfg, include_overlays=include_overlays
        )
        if nifty_ver != "unknown":
            source_data_version = nifty_ver

        # Preload CE and PE strike candle series
        ce_data: dict[float, tuple[Instrument | None, list[dict[str, Any]], dict[str, Any]]] = {}
        pe_data: dict[float, tuple[Instrument | None, list[dict[str, Any]], dict[str, Any]]] = {}

        for strike in ce_strikes:
            inst = resolve_historical_contract(db, trade_date, expiry, strike, "CE")
            if inst:
                c_series, ver, ov = _load_candle_series_with_warmup(
                    db, inst.instrument_key, trade_date, tf, ind_cfg=ind_cfg, include_overlays=include_overlays
                )
                if ver != "unknown":
                    source_data_version = ver
                ce_data[strike] = (inst, c_series, ov)
            else:
                ce_data[strike] = (None, [], {})

        for strike in pe_strikes:
            inst = resolve_historical_contract(db, trade_date, expiry, strike, "PE")
            if inst:
                c_series, ver, ov = _load_candle_series_with_warmup(
                    db, inst.instrument_key, trade_date, tf, ind_cfg=ind_cfg, include_overlays=include_overlays
                )
                if ver != "unknown":
                    source_data_version = ver
                pe_data[strike] = (inst, c_series, ov)
            else:
                pe_data[strike] = (None, [], {})

        nifty_rsi_by_epoch = {
            int(c["epoch_sec"]): (c.get("prev_rsi"), c.get("rsi"))
            for c in nifty_candles
        }

        tf_trades: list[dict[str, Any]] = []
        no_trade_reports: list[dict[str, Any]] = []
        ce_charts: dict[str, Any] = {}
        pe_charts: dict[str, Any] = {}

        def _get_opp_map(
            option_type: str,
            strike: float,
            cur_tf: str = tf,
            cur_ce_data: dict[float, tuple[Instrument | None, list[dict[str, Any]], dict[str, Any]]] = ce_data,
            cur_pe_data: dict[float, tuple[Instrument | None, list[dict[str, Any]], dict[str, Any]]] = pe_data,
        ) -> dict[int, float | None]:
            if option_type == "CE":
                if single_pe_selected and pe_strikes:
                    opp_strike = pe_strikes[0]
                    opp_tuple = cur_pe_data.get(opp_strike)
                else:
                    opp_tuple = cur_pe_data.get(strike)
                    if opp_tuple is None:
                        opp_inst = resolve_historical_contract(db, trade_date, expiry, strike, "PE")
                        opp_candles = (
                            _load_candle_series_with_warmup(db, opp_inst.instrument_key, trade_date, cur_tf, ind_cfg=ind_cfg, include_overlays=include_overlays)[0]
                            if opp_inst
                            else []
                        )
                        opp_tuple = (opp_inst, opp_candles, {})
                return {c["epoch_sec"]: c["rsi"] for c in (opp_tuple[1] if opp_tuple else [])}
            else:
                if single_ce_selected and ce_strikes:
                    opp_strike = ce_strikes[0]
                    opp_tuple = cur_ce_data.get(opp_strike)
                else:
                    opp_tuple = cur_ce_data.get(strike)
                    if opp_tuple is None:
                        opp_inst = resolve_historical_contract(db, trade_date, expiry, strike, "CE")
                        opp_candles = (
                            _load_candle_series_with_warmup(db, opp_inst.instrument_key, trade_date, cur_tf, ind_cfg=ind_cfg, include_overlays=include_overlays)[0]
                            if opp_inst
                            else []
                        )
                        opp_tuple = (opp_inst, opp_candles, {})
                return {c["epoch_sec"]: c["rsi"] for c in (opp_tuple[1] if opp_tuple else [])}

        for strike, (inst, candles, ov) in ce_data.items():
            if inst is None:
                no_trade_reports.append(
                    {
                        "option_type": "CE",
                        "strike_price": strike,
                        "expiry": expiry,
                        "trade_date": trade_date,
                        "message": "No trade generated for this strike on this date.",
                        "reason": "Historical instrument mapping was not verified",
                    }
                )
                continue
            opp_map = _get_opp_map("CE", strike)
            qty = (inst.lot_size or 75) * lots
            leg_trades, annotated, reason = _run_single_leg_backtest(
                candles=candles,
                opp_rsi_by_epoch=opp_map,
                nifty_rsi_by_epoch=nifty_rsi_by_epoch,
                instrument=inst,
                trade_date=trade_date,
                timeframe=tf,
                quantity=qty,
                charges_per_trade=charges_per_order * 2.0,
                allow_incomplete_5m=allow_incomplete_5m,
            )
            tf_trades.extend(leg_trades)
            ce_charts[str(int(strike))] = {
                "instrument_key": inst.instrument_key,
                "trading_symbol": inst.trading_symbol,
                "strike_price": strike,
                "expiry": expiry,
                "option_type": "CE",
                "lot_size": inst.lot_size,
                "candles": annotated,
                "overlays": ov,
                "no_trade_reason": reason,
            }
            if not leg_trades:
                no_trade_reports.append(
                    {
                        "option_type": "CE",
                        "strike_price": strike,
                        "instrument_key": inst.instrument_key,
                        "trading_symbol": inst.trading_symbol,
                        "expiry": expiry,
                        "trade_date": trade_date,
                        "message": "No trade generated for this strike on this date.",
                        "reason": reason,
                    }
                )

        for strike, (inst, candles, ov) in pe_data.items():
            if inst is None:
                no_trade_reports.append(
                    {
                        "option_type": "PE",
                        "strike_price": strike,
                        "expiry": expiry,
                        "trade_date": trade_date,
                        "message": "No trade generated for this strike on this date.",
                        "reason": "Historical instrument mapping was not verified",
                    }
                )
                continue
            opp_map = _get_opp_map("PE", strike)
            qty = (inst.lot_size or 75) * lots
            leg_trades, annotated, reason = _run_single_leg_backtest(
                candles=candles,
                opp_rsi_by_epoch=opp_map,
                nifty_rsi_by_epoch=nifty_rsi_by_epoch,
                instrument=inst,
                trade_date=trade_date,
                timeframe=tf,
                quantity=qty,
                charges_per_trade=charges_per_order * 2.0,
                allow_incomplete_5m=allow_incomplete_5m,
            )
            tf_trades.extend(leg_trades)
            pe_charts[str(int(strike))] = {
                "instrument_key": inst.instrument_key,
                "trading_symbol": inst.trading_symbol,
                "strike_price": strike,
                "expiry": expiry,
                "option_type": "PE",
                "lot_size": inst.lot_size,
                "candles": annotated,
                "overlays": ov,
                "no_trade_reason": reason,
            }
            if not leg_trades:
                no_trade_reports.append(
                    {
                        "option_type": "PE",
                        "strike_price": strike,
                        "instrument_key": inst.instrument_key,
                        "trading_symbol": inst.trading_symbol,
                        "expiry": expiry,
                        "trade_date": trade_date,
                        "message": "No trade generated for this strike on this date.",
                        "reason": reason,
                    }
                )

        # Final-bar entry signals have no executable fill and therefore no entry_epoch.
        # Keep them after real fills without comparing None and int values.
        tf_trades.sort(
            key=lambda t: (
                t["entry_epoch"] if t.get("entry_epoch") is not None else float("inf"),
                t["option_type"],
                t["strike_price"],
            )
        )
        for idx, t in enumerate(tf_trades, start=1):
            t["trade_number"] = idx
            if persist and t.get("entry_timestamp") is not None and t.get("entry_price") is not None:
                all_db_results.append(
                    BacktestResult(
                        run_id=run_id,
                        timeframe=tf,
                        trade_number=idx,
                        trade_date=t["trade_date"],
                        instrument_key=t["instrument_key"],
                        trading_symbol=t["trading_symbol"],
                        option_type=t["option_type"],
                        strike_price=t["strike_price"],
                        expiry=t["expiry"],
                        entry_signal_timestamp=t.get("entry_signal_timestamp"),
                        entry_signal_price=t.get("entry_signal_price"),
                        entry_timestamp=t["entry_timestamp"],
                        entry_price=t["entry_price"],
                        entry_rsi=t["entry_rsi"],
                        exit_signal_timestamp=t.get("exit_signal_timestamp"),
                        exit_signal_price=t.get("exit_signal_price"),
                        exit_timestamp=t["exit_timestamp"],
                        exit_price=t["exit_price"],
                        exit_rsi=t["exit_rsi"],
                        points=t["points"],
                        quantity=t["quantity"],
                        gross_pnl=t["gross_pnl"],
                        charges=t["charges"],
                        net_pnl=t["net_pnl"],
                        entry_explanation=t["entry_explanation"],
                        exit_explanation=t["exit_explanation"],
                        unresolved=t["unresolved"],
                    )
                )

        stats = _compute_summary_stats(tf_trades)
        sections[tf] = {
            "timeframe": tf,
            "nifty_chart": {
                "instrument_key": UNDERLYING_KEY,
                "trading_symbol": "NIFTY 50",
                "candles": nifty_candles,
                "overlays": nifty_overlays,
            },
            "ce_charts": ce_charts,
            "pe_charts": pe_charts,
            "trades": tf_trades,
            "no_trade_reports": no_trade_reports,
            "summary": stats,
        }

    if persist:
        run_obj = BacktestRun(
            run_id=run_id,
            strategy_version=STRATEGY_VERSION,
            source_data_version=source_data_version,
            trade_date=trade_date,
            expiry=expiry,
            timeframe_mode=timeframe_mode,
            ce_strikes_json=ce_strikes,
            pe_strikes_json=pe_strikes,
            summary_json={tf: sections[tf]["summary"] for tf in timeframes},
        )
        db.add(run_obj)
        db.flush()
        db.add_all(all_db_results)
        db.commit()

    return {
        "run_id": run_id,
        "strategy_version": STRATEGY_VERSION,
        "source_data_version": source_data_version,
        "trade_date": trade_date,
        "expiry": expiry,
        "timeframe_mode": timeframe_mode,
        "ordered_timeframes": timeframes,  # Always ["1m", "5m"] when "both"
        "sections": sections,
    }


def export_backtest_csv(backtest_payload: dict[str, Any]) -> str:
    """Export backtest trade results across ordered timeframes to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "run_id",
            "strategy_version",
            "source_data_version",
            "timeframe",
            "trade_number",
            "date",
            "instrument_key",
            "trading_symbol",
            "option_type",
            "strike_price",
            "expiry",
            "entry_timestamp",
            "entry_price",
            "entry_rsi",
            "exit_timestamp",
            "exit_price",
            "exit_rsi",
            "points",
            "quantity",
            "gross_pnl",
            "charges",
            "net_pnl",
            "unresolved",
            "entry_explanation",
            "exit_explanation",
        ]
    )
    for tf in backtest_payload.get("ordered_timeframes", []):
        sec = backtest_payload["sections"].get(tf, {})
        for t in sec.get("trades", []):
            writer.writerow(
                [
                    backtest_payload["run_id"],
                    backtest_payload["strategy_version"],
                    backtest_payload["source_data_version"],
                    tf,
                    t["trade_number"],
                    t["trade_date"],
                    t["instrument_key"],
                    t["trading_symbol"],
                    t["option_type"],
                    t["strike_price"],
                    t["expiry"],
                    t["entry_timestamp"],
                    t["entry_price"],
                    t["entry_rsi"],
                    t["exit_timestamp"] or "",
                    t["exit_price"] if t["exit_price"] is not None else "",
                    t["exit_rsi"] if t["exit_rsi"] is not None else "",
                    t["points"] if t["points"] is not None else "",
                    t["quantity"],
                    t["gross_pnl"] if t["gross_pnl"] is not None else "",
                    t["charges"],
                    t["net_pnl"] if t["net_pnl"] is not None else "",
                    t["unresolved"],
                    t["entry_explanation"],
                    t["exit_explanation"],
                ]
            )
    return buf.getvalue()
