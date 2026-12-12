"""
Sandboxed, Deterministic Pine Script Bar-by-Bar Execution Runtime (Section 20).

- Zero arbitrary eval/exec, zero filesystem/network/broker access.
- Wall-clock & bar count resource limits.
- Persistent `var` state across sessions (never resets per day unless scripted).
- Exact series indexing `series[offset]` with strict `offset >= 0`.
- Distinguishes signal candle timestamp, order timestamp, and fill timestamp.
"""
from __future__ import annotations

import math
import time
from collections import deque
from typing import Any

from app.indicators.rsi import _rsi_from_avgs
from app.pine_engine.parser import (
    AssignStmt,
    BinaryNode,
    BoolLit,
    CallNode,
    CompiledScript,
    ExprStmt,
    IdentNode,
    IfStmt,
    IndexNode,
    NumberLit,
    StringLit,
    TernaryNode,
    UnaryNode,
)

MAX_BARS_LIMIT = 200_000
MAX_EXEC_SECONDS = 5.0


def _is_na(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return True
    return False


class _TaStateStore:
    """Maintains per-AST-call-site historical series state across bars."""

    def __init__(self) -> None:
        self.series: dict[int, list[Any]] = {}
        self.rma_state: dict[int, dict[str, Any]] = {}
        self.ema_state: dict[int, dict[str, Any]] = {}
        self.rsi_state: dict[int, dict[str, Any]] = {}
        self.bars_since_state: dict[int, int | None] = {}
        self.valuewhen_state: dict[int, deque[Any]] = {}
        self.fixnan_state: dict[int, Any] = {}

    def push(self, key: int, val: Any) -> None:
        lst = self.series.setdefault(key, [])
        lst.append(val)

    def get_offset(self, key: int, offset: int) -> Any:
        lst = self.series.get(key)
        if not lst or offset < 0 or offset >= len(lst):
            return None
        return lst[-1 - offset]


class PineRuntimeError(Exception):
    pass


def execute_pine_on_candles(
    compiled: CompiledScript,
    candles: list[dict[str, Any]],
    user_inputs: dict[str, Any] | None = None,
    instrument_meta: dict[str, Any] | None = None,
    execution_settings: dict[str, Any] | None = None,
    trade_start_epoch: int | None = None,
) -> dict[str, Any]:
    """
    Execute a compiled Pine Script chronologically over a single instrument's candles.
    Returns trades, visual plots/markers, per-bar verification records, and diagnostics.
    """
    if not compiled.compiled_ok:
        return {
            "trades": [],
            "bars": [],
            "plots": [],
            "markers": [],
            "diagnostics": [d.to_dict() for d in compiled.diagnostics],
            "execution_assumptions": {},
            "no_trade_reason": "Script compilation failed",
        }

    if len(candles) > MAX_BARS_LIMIT:
        raise PineRuntimeError(f"Candle count {len(candles)} exceeds sandbox limit {MAX_BARS_LIMIT}")

    t_start = time.monotonic()
    # Allow longer but bounded execution windows for large, legitimate one-year
    # datasets. The per-bar interpreter remains sandboxed and capped at 30 sec.
    max_exec_seconds = max(5.0, min(30.0, 5.0 + (len(candles) / 5000.0)))
    inputs_override = user_inputs or {}
    exec_cfg = execution_settings or {}
    meta = instrument_meta or {}

    qty_override = exec_cfg.get("quantity")
    lots_override = exec_cfg.get("lots")
    lot_size = int(meta.get("lot_size") or 75)
    tick_size = float(meta.get("tick_size") or exec_cfg.get("tick_size") or 0.05)
    if tick_size <= 0:
        raise PineRuntimeError("Instrument tick_size must be greater than zero")
    configured_qty = int(qty_override) if qty_override else (int(lots_override) * lot_size if lots_override and int(lots_override) > 0 else None)

    process_on_close = bool(
        exec_cfg.get("execution_model") == "signal_candle_close"
        or (exec_cfg.get("execution_model") in {None, "tradingview_default"} and compiled.strategy_meta.get("process_orders_on_close"))
    )
    execution_model_used = "signal_candle_close" if process_on_close else "next_bar_open"

    commission_per_order = float(exec_cfg.get("charges_per_order", compiled.strategy_meta.get("commission_value", 0.0)))
    if exec_cfg.get("slippage") is None:
        slippage_price = float(compiled.strategy_meta.get("slippage", 0.0)) * tick_size
        slippage_source = "strategy_declared_ticks"
    else:
        slippage_price = float(exec_cfg["slippage"])
        slippage_source = "ui_override_points"
    pyramiding = int(exec_cfg.get("pyramiding", compiled.strategy_meta.get("pyramiding", 0)))
    if pyramiding != 0:
        raise PineRuntimeError(
            "Pyramiding is not supported by this single-position backtester. Set pyramiding=0 to avoid inaccurate position and P&L simulation."
        )

    # Indicator signal mapping (for indicator() scripts)
    entry_signal_name = exec_cfg.get("entry_signal_name")
    exit_signal_name = exec_cfg.get("exit_signal_name")

    diags: list[dict[str, Any]] = [d.to_dict() for d in compiled.diagnostics]
    ta_store = _TaStateStore()

    # Variable history: var_name -> list of values per bar
    var_history: dict[str, list[Any]] = {}
    persistent_vars: set[str] = set()
    current_vars: dict[str, Any] = {}

    # Built-in history
    builtin_series: dict[str, list[Any]] = {
        "open": [],
        "high": [],
        "low": [],
        "close": [],
        "volume": [],
        "hl2": [],
        "hlc3": [],
        "ohlc4": [],
        "bar_index": [],
        "time": [],
    }

    # Visual outputs
    plots_by_name: dict[str, list[dict[str, Any]]] = {}
    markers: list[dict[str, Any]] = []
    signal_flags_by_bar: list[dict[str, bool]] = []
    bars_verification: list[dict[str, Any]] = []

    # Strategy position & pending order state
    open_position: dict[str, Any] | None = None
    pending_orders: list[dict[str, Any]] = []
    trading_enabled = trade_start_epoch is None
    trades: list[dict[str, Any]] = []
    equity = float(compiled.strategy_meta.get("initial_capital", 100000.0))
    closed_trades_count = 0

    def _get_series_val(name: str, offset: int) -> Any:
        if offset < 0:
            raise PineRuntimeError(f"Look-ahead indexing [{offset}] is forbidden")
        if name in builtin_series:
            lst = builtin_series[name]
            return lst[-1 - offset] if offset < len(lst) else None
        if name in var_history:
            lst = var_history[name]
            return lst[-1 - offset] if offset < len(lst) else None
        return None

    def _resolve_order_qty(qty_arg: Any) -> int:
        # Pine's explicit qty is a contract/lot count and takes precedence over
        # the UI's default-lot override. Convert option contracts to exchange units.
        if qty_arg is not None and not _is_na(qty_arg) and float(qty_arg) > 0:
            return int(round(float(qty_arg))) * lot_size
        if configured_qty is not None and configured_qty > 0:
            return configured_qty
        qty_type = str(compiled.strategy_meta.get("default_qty_type", "strategy.fixed"))
        if qty_type != "strategy.fixed":
            raise PineRuntimeError(
                f"default_qty_type={qty_type} is not supported. Use strategy.fixed or set a positive Lots override."
            )
        def_qty = float(compiled.strategy_meta.get("default_qty_value", 1.0))
        return max(1, int(round(def_qty))) * lot_size

    def _fill_entry(order: dict[str, Any], fill_bar: dict[str, Any], fill_idx: int, fill_px: float) -> None:
        nonlocal open_position
        if open_position is not None and pyramiding <= 0:
            return
        px = fill_px + slippage_price
        if open_position is None:
            open_position = {
                "id": order["id"],
                "entry_idx": fill_idx,
                "entry_date": fill_bar["trading_date"],
                "entry_time": fill_bar["timestamp"],
                "entry_signal_candle": order["signal_candle_timestamp"],
                "entry_order_time": order["order_timestamp"],
                "entry_fill_time": fill_bar["timestamp"],
                "entry_price": px,
                "quantity": order["quantity"],
                "entry_charges": commission_per_order,
                "entry_reason": order["reason"],
                "stop_price": None,
                "limit_price": None,
                "trail_activation_price": None,
                "trail_offset_price": None,
                "trail_active": False,
                "trail_best_price": None,
                "trail_stop_price": None,
            }

    def _fill_exit(order_reason: str, sig_ts: str, ord_ts: str, fill_bar: dict[str, Any], fill_idx: int, fill_px: float) -> None:
        nonlocal open_position, equity, closed_trades_count
        if open_position is None:
            return
        px = max(tick_size, fill_px - slippage_price)
        qty = open_position["quantity"]
        pts = px - open_position["entry_price"]
        gross = pts * qty
        charges = open_position["entry_charges"] + commission_per_order
        net = gross - charges
        equity += net
        closed_trades_count += 1

        entry_epoch = candles[open_position["entry_idx"]]["epoch_sec"]
        hold_mins = max(0, (fill_bar["epoch_sec"] - entry_epoch) // 60)

        trades.append(
            {
                "trade_number": closed_trades_count,
                "instrument_key": meta.get("instrument_key", ""),
                "trading_symbol": meta.get("trading_symbol", ""),
                "option_type": meta.get("option_type", meta.get("instrument_type", "SPOT")),
                "strike_price": meta.get("strike_price"),
                "expiry": meta.get("expiry"),
                "entry_date": open_position["entry_date"],
                "entry_time": open_position["entry_time"],
                "entry_signal_candle": open_position["entry_signal_candle"],
                "entry_order_time": open_position["entry_order_time"],
                "entry_fill_time": open_position["entry_fill_time"],
                "entry_price": round(open_position["entry_price"], 4),
                "exit_date": fill_bar["trading_date"],
                "exit_time": fill_bar["timestamp"],
                "exit_signal_candle": sig_ts,
                "exit_order_time": ord_ts,
                "exit_fill_time": fill_bar["timestamp"],
                "exit_price": round(px, 4),
                "quantity": qty,
                "points": round(pts, 4),
                "gross_pnl": round(gross, 2),
                "charges": round(charges, 2),
                "net_pnl": round(net, 2),
                "holding_bars": fill_idx - open_position["entry_idx"],
                "holding_minutes": hold_mins,
                "entry_reason": open_position["entry_reason"],
                "exit_reason": order_reason,
                "unresolved": False,
            }
        )
        markers.append(
            {
                "epoch_sec": candles[open_position["entry_idx"]]["epoch_sec"],
                "timestamp": open_position["entry_time"],
                "position": "belowBar",
                "color": "#16a34a",
                "shape": "arrowUp",
                "text": f"BUY @ {open_position['entry_price']:.1f}",
            }
        )
        markers.append(
            {
                "epoch_sec": fill_bar["epoch_sec"],
                "timestamp": fill_bar["timestamp"],
                "position": "aboveBar",
                "color": "#dc2626",
                "shape": "arrowDown",
                "text": f"EXIT @ {px:.1f}",
            }
        )
        open_position = None

    def _eval_expr(node: Any, bar_idx: int, cur_bar: dict[str, Any]) -> Any:
        if isinstance(node, (NumberLit, StringLit, BoolLit)):
            return node.value
        if isinstance(node, IdentNode):
            nm = node.name
            if nm == "na":
                return None
            if nm == "strategy.position_size":
                return float(open_position["quantity"]) if open_position else 0.0
            if nm == "strategy.position_avg_price":
                return float(open_position["entry_price"]) if open_position else None
            if nm == "strategy.opentrades":
                return 1 if open_position else 0
            if nm == "strategy.closedtrades":
                return closed_trades_count
            if nm == "strategy.equity":
                return equity
            if nm in {
                "strategy.long", "strategy.short", "strategy.cash", "strategy.fixed",
                "strategy.percent_of_equity", "strategy.commission.percent", "strategy.commission.cash_per_order",
                "color.green", "color.red", "color.blue", "color.white", "color.orange", "color.yellow", "color.purple",
                "shape.triangleup", "shape.triangledown", "shape.labelup", "shape.labeldown", "shape.circle",
                "location.belowbar", "location.abovebar", "size.tiny", "size.small", "size.normal",
            }:
                return nm
            if nm in current_vars:
                return current_vars[nm]
            if nm in builtin_series:
                return builtin_series[nm][-1]
            return None

        if isinstance(node, IndexNode):
            off = _eval_expr(node.offset, bar_idx, cur_bar)
            if _is_na(off):
                return None
            off_int = int(off)
            if off_int < 0:
                raise PineRuntimeError(f"Look-ahead negative index [{off_int}] at line {node.line}")
            if isinstance(node.target, IdentNode):
                return _get_series_val(node.target.name, off_int)
            # Indexed expression (e.g. ta.rsi(close, 14)[1])
            val_now = _eval_expr(node.target, bar_idx, cur_bar)
            key = id(node.target)
            if len(ta_store.series.get(key, [])) <= bar_idx:
                ta_store.push(key, val_now)
            return ta_store.get_offset(key, off_int)

        if isinstance(node, UnaryNode):
            val = _eval_expr(node.operand, bar_idx, cur_bar)
            if node.op == "not":
                return not bool(val) if not _is_na(val) else True
            if _is_na(val):
                return None
            return -float(val) if node.op == "-" else float(val)

        if isinstance(node, BinaryNode):
            if node.op == "and":
                left_value = _eval_expr(node.left, bar_idx, cur_bar)
                return bool(left_value) and bool(_eval_expr(node.right, bar_idx, cur_bar))
            if node.op == "or":
                left_value = _eval_expr(node.left, bar_idx, cur_bar)
                return bool(left_value) or bool(_eval_expr(node.right, bar_idx, cur_bar))
            left_value = _eval_expr(node.left, bar_idx, cur_bar)
            right_value = _eval_expr(node.right, bar_idx, cur_bar)
            if node.op == "==":
                return False if (_is_na(left_value) or _is_na(right_value)) else left_value == right_value
            if node.op == "!=":
                return True if (_is_na(left_value) or _is_na(right_value)) else left_value != right_value
            if _is_na(left_value) or _is_na(right_value):
                return False if node.op in {"<", "<=", ">", ">="} else None
            lf, rf = float(left_value), float(right_value)
            if node.op == "+":
                return lf + rf
            if node.op == "-":
                return lf - rf
            if node.op == "*":
                return lf * rf
            if node.op == "/":
                return (lf / rf) if rf != 0.0 else None
            if node.op == "%":
                return (lf % rf) if rf != 0.0 else None
            if node.op == "<":
                return lf < rf
            if node.op == "<=":
                return lf <= rf
            if node.op == ">":
                return lf > rf
            if node.op == ">=":
                return lf >= rf

        if isinstance(node, TernaryNode):
            c = _eval_expr(node.cond, bar_idx, cur_bar)
            return _eval_expr(node.true_expr, bar_idx, cur_bar) if bool(c) else _eval_expr(node.false_expr, bar_idx, cur_bar)

        if isinstance(node, CallNode):
            return _eval_call(node, bar_idx, cur_bar)

        return None

    def _get_args_dict(node: CallNode, pos_names: list[str], bar_idx: int, cur_bar: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        pos_i = 0
        for a in node.args:
            val = _eval_expr(a.value, bar_idx, cur_bar)
            if a.name is not None:
                out[a.name] = val
            elif pos_i < len(pos_names):
                out[pos_names[pos_i]] = val
                pos_i += 1
        return out

    def _eval_call(node: CallNode, bar_idx: int, cur_bar: dict[str, Any]) -> Any:
        fn = node.func_name
        site_id = id(node)

        if fn in {"indicator", "study", "strategy"}:
            return None

        if fn in {"input", "input.int", "input.float", "input.bool", "input.string", "input.source"}:
            args = _get_args_dict(node, ["defval", "title"], bar_idx, cur_bar)
            return args.get("defval")

        if fn in {"nz"}:
            args = _get_args_dict(node, ["source", "replacement"], bar_idx, cur_bar)
            src = args.get("source")
            rep = args.get("replacement", 0.0)
            return rep if _is_na(src) else src

        if fn == "na":
            args = _get_args_dict(node, ["x"], bar_idx, cur_bar)
            return _is_na(args.get("x"))

        if fn == "iff":
            args = _get_args_dict(node, ["cond", "then", "else"], bar_idx, cur_bar)
            return args.get("then") if bool(args.get("cond")) else args.get("else")

        if fn == "fixnan":
            args = _get_args_dict(node, ["source"], bar_idx, cur_bar)
            v = args.get("source")
            if not _is_na(v):
                ta_store.fixnan_state[site_id] = v
                return v
            return ta_store.fixnan_state.get(site_id)

        if fn in {"math.max", "max"}:
            vals = [_eval_expr(a.value, bar_idx, cur_bar) for a in node.args]
            return None if any(_is_na(v) for v in vals) else max(float(v) for v in vals)
        if fn in {"math.min", "min"}:
            vals = [_eval_expr(a.value, bar_idx, cur_bar) for a in node.args]
            return None if any(_is_na(v) for v in vals) else min(float(v) for v in vals)
        if fn in {"math.abs", "abs"}:
            v = _eval_expr(node.args[0].value, bar_idx, cur_bar)
            return None if _is_na(v) else abs(float(v))
        if fn in {"math.round", "round"}:
            args = _get_args_dict(node, ["number", "precision"], bar_idx, cur_bar)
            v = args.get("number")
            if _is_na(v):
                return None
            prec = int(args.get("precision") or 0)
            return round(float(v), prec) if prec > 0 else round(float(v))
        if fn in {"math.floor", "floor"}:
            v = _eval_expr(node.args[0].value, bar_idx, cur_bar)
            return None if _is_na(v) else math.floor(float(v))
        if fn in {"math.ceil", "ceil"}:
            v = _eval_expr(node.args[0].value, bar_idx, cur_bar)
            return None if _is_na(v) else math.ceil(float(v))
        if fn in {"math.sqrt", "sqrt"}:
            v = _eval_expr(node.args[0].value, bar_idx, cur_bar)
            return None if (_is_na(v) or float(v) < 0) else math.sqrt(float(v))

        # --- Technical Analysis Functions ---
        if fn in {"ta.sma", "sma"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            ta_store.push(site_id, None if _is_na(src) else float(src))
            vals = [v for v in ta_store.series[site_id][-length:] if v is not None]
            return (sum(vals) / length) if len(ta_store.series[site_id]) >= length and len(vals) == length else None

        if fn in {"ta.ema", "ema"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            st = ta_store.ema_state.setdefault(site_id, {"buf": [], "ema": None})
            if _is_na(src):
                return st["ema"]
            fv = float(src)
            if st["ema"] is None:
                st["buf"].append(fv)
                if len(st["buf"]) == length:
                    st["ema"] = sum(st["buf"]) / length
            else:
                alpha = 2.0 / (length + 1.0)
                st["ema"] = alpha * fv + (1.0 - alpha) * st["ema"]
            return st["ema"]

        if fn in {"ta.rma", "rma"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            st = ta_store.rma_state.setdefault(site_id, {"buf": [], "rma": None})
            if _is_na(src):
                return st["rma"]
            fv = float(src)
            if st["rma"] is None:
                st["buf"].append(fv)
                if len(st["buf"]) == length:
                    st["rma"] = sum(st["buf"]) / length
            else:
                st["rma"] = ((st["rma"] * (length - 1)) + fv) / length
            return st["rma"]

        if fn in {"ta.rsi", "rsi"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            st = ta_store.rsi_state.setdefault(site_id, {"prev": None, "gains": [], "losses": [], "avg_g": None, "avg_l": None})
            if _is_na(src):
                return None
            fv = float(src)
            if st["prev"] is None:
                st["prev"] = fv
                return None
            diff = fv - st["prev"]
            st["prev"] = fv
            g = diff if diff > 0.0 else 0.0
            loss_value = -diff if diff < 0.0 else 0.0
            if st["avg_g"] is None:
                st["gains"].append(g)
                st["losses"].append(loss_value)
                if len(st["gains"]) == length:
                    st["avg_g"] = sum(st["gains"]) / length
                    st["avg_l"] = sum(st["losses"]) / length
                    return _rsi_from_avgs(st["avg_g"], st["avg_l"])
                return None
            st["avg_g"] = ((st["avg_g"] * (length - 1)) + g) / length
            st["avg_l"] = ((st["avg_l"] * (length - 1)) + loss_value) / length
            return _rsi_from_avgs(st["avg_g"], st["avg_l"])

        if fn in {"ta.highest", "highest"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            ta_store.push(site_id, None if _is_na(src) else float(src))
            win = [v for v in ta_store.series[site_id][-length:] if v is not None]
            return max(win) if len(ta_store.series[site_id]) >= length and len(win) == length else None

        if fn in {"ta.lowest", "lowest"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            ta_store.push(site_id, None if _is_na(src) else float(src))
            win = [v for v in ta_store.series[site_id][-length:] if v is not None]
            return min(win) if len(ta_store.series[site_id]) >= length and len(win) == length else None

        if fn in {"ta.tr", "tr"}:
            high, low = float(cur_bar["high"]), float(cur_bar["low"])
            pc = builtin_series["close"][-2] if len(builtin_series["close"]) >= 2 else None
            return (high - low) if pc is None else max(high - low, abs(high - pc), abs(low - pc))

        if fn in {"ta.atr", "atr"}:
            args = _get_args_dict(node, ["length"], bar_idx, cur_bar)
            length = max(1, int(args.get("length") or 14))
            high, low = float(cur_bar["high"]), float(cur_bar["low"])
            pc = builtin_series["close"][-2] if len(builtin_series["close"]) >= 2 else None
            tr_val = (high - low) if pc is None else max(high - low, abs(high - pc), abs(low - pc))
            st = ta_store.rma_state.setdefault(site_id, {"buf": [], "rma": None})
            if st["rma"] is None:
                st["buf"].append(tr_val)
                if len(st["buf"]) == length:
                    st["rma"] = sum(st["buf"]) / length
            else:
                st["rma"] = ((st["rma"] * (length - 1)) + tr_val) / length
            return st["rma"]

        if fn in {"ta.change", "change"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 1))
            ta_store.push(site_id, None if _is_na(src) else float(src))
            prev = ta_store.get_offset(site_id, length)
            return (float(src) - float(prev)) if (not _is_na(src) and not _is_na(prev)) else None

        if fn in {"ta.crossover", "crossover"}:
            args = _get_args_dict(node, ["source1", "source2"], bar_idx, cur_bar)
            a, b = args.get("source1"), args.get("source2")
            ta_store.push(site_id, (None if _is_na(a) else float(a), None if _is_na(b) else float(b)))
            if len(ta_store.series[site_id]) < 2:
                return False
            a_prev, b_prev = ta_store.series[site_id][-2]
            a_curr, b_curr = ta_store.series[site_id][-1]
            if a_prev is None or b_prev is None or a_curr is None or b_curr is None:
                return False
            return a_prev <= b_prev and a_curr > b_curr

        if fn in {"ta.crossunder", "crossunder"}:
            args = _get_args_dict(node, ["source1", "source2"], bar_idx, cur_bar)
            a, b = args.get("source1"), args.get("source2")
            ta_store.push(site_id, (None if _is_na(a) else float(a), None if _is_na(b) else float(b)))
            if len(ta_store.series[site_id]) < 2:
                return False
            a_prev, b_prev = ta_store.series[site_id][-2]
            a_curr, b_curr = ta_store.series[site_id][-1]
            if a_prev is None or b_prev is None or a_curr is None or b_curr is None:
                return False
            return a_prev >= b_prev and a_curr < b_curr

        if fn in {"ta.barssince", "barssince"}:
            cond = bool(_eval_expr(node.args[0].value, bar_idx, cur_bar))
            if cond:
                ta_store.bars_since_state[site_id] = 0
            elif ta_store.bars_since_state.get(site_id) is not None:
                ta_store.bars_since_state[site_id] = ta_store.bars_since_state[site_id] + 1  # type: ignore[operator]
            return ta_store.bars_since_state.get(site_id)

        if fn in {"ta.valuewhen", "valuewhen"}:
            args = _get_args_dict(node, ["condition", "source", "occurrence"], bar_idx, cur_bar)
            dq = ta_store.valuewhen_state.setdefault(site_id, deque(maxlen=50))
            if bool(args.get("condition")):
                dq.appendleft(args.get("source"))
            occ = int(args.get("occurrence") or 0)
            return dq[occ] if 0 <= occ < len(dq) else None

        if fn in {"ta.stdev", "stdev"}:
            args = _get_args_dict(node, ["source", "length"], bar_idx, cur_bar)
            src, length = args.get("source"), max(1, int(args.get("length") or 14))
            ta_store.push(site_id, None if _is_na(src) else float(src))
            win = [v for v in ta_store.series[site_id][-length:] if v is not None]
            if len(win) < length:
                return None
            mean = sum(win) / length
            return math.sqrt(sum((x - mean) ** 2 for x in win) / length)

        # --- Plots & Visual Signals ---
        if fn == "plot":
            args = _get_args_dict(node, ["series", "title", "color"], bar_idx, cur_bar)
            name = str(args.get("title") or f"plot_{node.line}")
            val = args.get("series")
            if not _is_na(val):
                plots_by_name.setdefault(name, []).append(
                    {"epoch_sec": cur_bar["epoch_sec"], "timestamp": cur_bar["timestamp"], "value": float(val)}
                )
            return None

        if fn == "hline":
            return None

        if fn in {"plotshape", "plotchar", "alertcondition"}:
            pos_names = ["series", "title"] if fn != "alertcondition" else ["condition", "title"]
            args = _get_args_dict(node, pos_names, bar_idx, cur_bar)
            cond_val = bool(args.get("series") if fn != "alertcondition" else args.get("condition"))
            name = str(args.get("title") or f"{fn}_{node.line}")
            signal_flags_by_bar[-1][name] = cond_val
            if cond_val and fn != "alertcondition":
                markers.append(
                    {
                        "epoch_sec": cur_bar["epoch_sec"],
                        "timestamp": cur_bar["timestamp"],
                        "position": "belowBar" if args.get("location") == "location.belowbar" else "aboveBar",
                        "color": "#38bdf8",
                        "shape": "circle",
                        "text": str(args.get("text") or name),
                    }
                )
            return None

        # --- Strategy Order Instructions ---
        if fn == "strategy.entry":
            args = _get_args_dict(node, ["id", "direction", "qty", "limit", "stop", "oca_name", "oca_type", "comment", "when"], bar_idx, cur_bar)
            if not trading_enabled or args.get("when") is False:
                return None
            direction = args.get("direction", "strategy.long")
            if direction == "strategy.short":
                diags.append(
                    {
                        "severity": "warning",
                        "line": node.line,
                        "column": node.col,
                        "message": f"Short entry '{args.get('id')}' skipped at {cur_bar['timestamp']}: NIFTY Options Buying Only scope forbids short selling.",
                    }
                )
                return None
            if open_position is not None and pyramiding <= 0:
                return None

            qty = _resolve_order_qty(args.get("qty"))
            order_id = str(args.get("id") or "Long")
            limit_px = float(args["limit"]) if not _is_na(args.get("limit")) else None
            stop_px = float(args["stop"]) if not _is_na(args.get("stop")) else None
            order_type = "LIMIT" if limit_px is not None else ("STOP" if stop_px is not None else "MARKET")
            order_obj = {
                "kind": "ENTRY",
                "id": order_id,
                "quantity": qty,
                "order_type": order_type,
                "limit": limit_px,
                "stop": stop_px,
                "signal_candle_timestamp": cur_bar["timestamp"],
                "order_timestamp": cur_bar["timestamp"],
                "reason": str(args.get("comment") or f"strategy.entry('{order_id}')"),
            }
            if process_on_close and order_type == "MARKET":
                _fill_entry(order_obj, cur_bar, bar_idx, float(cur_bar["close"]))
            else:
                pending_orders.append(order_obj)
            return None

        if fn in {"strategy.close", "strategy.close_all"}:
            pos_names = ["id", "comment", "qty", "qty_percent", "when"] if fn == "strategy.close" else ["comment", "when"]
            args = _get_args_dict(node, pos_names, bar_idx, cur_bar)
            if not trading_enabled or args.get("when") is False or open_position is None:
                return None
            if fn == "strategy.close":
                requested_id = args.get("id")
                if requested_id not in (None, "", open_position["id"]):
                    return None
                if not _is_na(args.get("qty")) and float(args["qty"]) < open_position["quantity"]:
                    raise PineRuntimeError("Partial strategy.close qty is not supported by this single-position engine.")
                if not _is_na(args.get("qty_percent")) and float(args["qty_percent"]) < 100.0:
                    raise PineRuntimeError("Partial strategy.close qty_percent is not supported by this single-position engine.")
            reason = str(args.get("comment") or f"{fn}('{args.get('id', 'all')}')")
            if process_on_close:
                _fill_exit(reason, cur_bar["timestamp"], cur_bar["timestamp"], cur_bar, bar_idx, float(cur_bar["close"]))
            else:
                pending_orders.append(
                    {
                        "kind": "CLOSE",
                        "order_type": "MARKET",
                        "signal_candle_timestamp": cur_bar["timestamp"],
                        "order_timestamp": cur_bar["timestamp"],
                        "reason": reason,
                    }
                )
            return None

        if fn == "strategy.exit":
            args = _get_args_dict(node, ["id", "from_entry", "qty", "qty_percent", "profit", "limit", "loss", "stop", "trail_points", "trail_price", "trail_offset", "oca_name", "comment", "when"], bar_idx, cur_bar)
            if not trading_enabled or args.get("when") is False or open_position is None:
                return None

            from_entry = args.get("from_entry")
            if from_entry not in (None, "", open_position["id"]):
                return None

            # This sandbox currently models one full long position at a time.
            # Reject partial exits rather than silently reporting a full close.
            if not _is_na(args.get("qty")) and float(args["qty"]) < open_position["quantity"]:
                raise PineRuntimeError("Partial strategy.exit qty is not supported by this single-position engine.")
            if not _is_na(args.get("qty_percent")) and float(args["qty_percent"]) < 100.0:
                raise PineRuntimeError("Partial strategy.exit qty_percent is not supported by this single-position engine.")

            entry_price = float(open_position["entry_price"])
            limit_candidates: list[float] = []
            if not _is_na(args.get("limit")):
                limit_candidates.append(float(args["limit"]))
            if not _is_na(args.get("profit")):
                profit_ticks = float(args["profit"])
                if profit_ticks < 0:
                    raise PineRuntimeError("strategy.exit profit must be zero or greater.")
                limit_candidates.append(entry_price + profit_ticks * tick_size)
            if limit_candidates:
                # For a long position Pine chooses whichever relative/absolute
                # take-profit level is expected to execute first.
                open_position["limit_price"] = min(limit_candidates)

            stop_candidates: list[float] = []
            if not _is_na(args.get("stop")):
                stop_candidates.append(float(args["stop"]))
            if not _is_na(args.get("loss")):
                loss_ticks = float(args["loss"])
                if loss_ticks < 0:
                    raise PineRuntimeError("strategy.exit loss must be zero or greater.")
                stop_candidates.append(entry_price - loss_ticks * tick_size)
            if stop_candidates:
                # For a long position the higher stop is reached first.
                open_position["stop_price"] = max(stop_candidates)

            trail_points = args.get("trail_points")
            trail_price = args.get("trail_price")
            trail_offset = args.get("trail_offset")
            if not _is_na(trail_points) or not _is_na(trail_price) or not _is_na(trail_offset):
                if _is_na(trail_offset) or (_is_na(trail_points) and _is_na(trail_price)):
                    raise PineRuntimeError(
                        "strategy.exit trailing orders require trail_offset and either trail_points or trail_price."
                    )
                activation_candidates: list[float] = []
                if not _is_na(trail_points):
                    activation_ticks = float(trail_points)
                    if activation_ticks < 0:
                        raise PineRuntimeError("strategy.exit trail_points must be zero or greater.")
                    activation_candidates.append(entry_price + activation_ticks * tick_size)
                if not _is_na(trail_price):
                    activation_candidates.append(float(trail_price))
                offset_ticks = float(trail_offset)
                if offset_ticks <= 0:
                    raise PineRuntimeError("strategy.exit trail_offset must be greater than zero.")
                activation = min(activation_candidates)
                offset_price = offset_ticks * tick_size
                if (
                    open_position.get("trail_activation_price") != activation
                    or open_position.get("trail_offset_price") != offset_price
                ):
                    open_position["trail_activation_price"] = activation
                    open_position["trail_offset_price"] = offset_price
                    open_position["trail_active"] = False
                    open_position["trail_best_price"] = None
                    open_position["trail_stop_price"] = None

            open_position["exit_comment"] = str(args.get("comment") or f"strategy.exit('{args.get('id', 'Exit')}')")
            return None

        raise PineRuntimeError(f"Unsupported function call '{fn}' at line {node.line}")

    def _exec_stmt(stmt: Any, bar_idx: int, cur_bar: dict[str, Any]) -> None:
        if isinstance(stmt, AssignStmt):
            if stmt.is_var:
                persistent_vars.add(stmt.name)
                if stmt.name in current_vars:
                    return  # var initializes only on bar 0 (or first execution)
            val = _eval_expr(stmt.expr, bar_idx, cur_bar)
            current_vars[stmt.name] = val
        elif isinstance(stmt, ExprStmt):
            _eval_expr(stmt.expr, bar_idx, cur_bar)
        elif isinstance(stmt, IfStmt):
            for cond, body in stmt.branches:
                if cond is None or bool(_eval_expr(cond, bar_idx, cur_bar)):
                    for sub in body:
                        _exec_stmt(sub, bar_idx, cur_bar)
                    break

    # --- Main Chronological Bar Loop ---
    for i, bar in enumerate(candles):
        trading_enabled = trade_start_epoch is None or int(bar["epoch_sec"]) >= trade_start_epoch
        if (i & 255) == 0 and (time.monotonic() - t_start) > max_exec_seconds:
            raise PineRuntimeError(f"Execution exceeded {max_exec_seconds:.1f}s sandbox CPU budget for {len(candles)} bars")

        o, h, low, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        v = float(bar.get("volume") or 0.0)
        builtin_series["open"].append(o)
        builtin_series["high"].append(h)
        builtin_series["low"].append(low)
        builtin_series["close"].append(c)
        builtin_series["volume"].append(v)
        builtin_series["hl2"].append((h + low) / 2.0)
        builtin_series["hlc3"].append((h + low + c) / 3.0)
        builtin_series["ohlc4"].append((o + h + low + c) / 4.0)
        builtin_series["bar_index"].append(i)
        builtin_series["time"].append(bar["epoch_sec"] * 1000)
        signal_flags_by_bar.append({})

        # Process pending next-bar orders at bar open / intrabar stop-limit
        if pending_orders:
            remaining: list[dict[str, Any]] = []
            for po in pending_orders:
                if po["kind"] == "CLOSE":
                    _fill_exit(po["reason"], po["signal_candle_timestamp"], po["order_timestamp"], bar, i, o)
                elif po["kind"] == "ENTRY":
                    if po["order_type"] == "MARKET":
                        _fill_entry(po, bar, i, o)
                    elif po["order_type"] == "LIMIT" and po["limit"] is not None:
                        if low <= po["limit"]:
                            _fill_entry(po, bar, i, min(o, po["limit"]))
                        else:
                            remaining.append(po)
                    elif po["order_type"] == "STOP" and po["stop"] is not None:
                        if h >= po["stop"]:
                            _fill_entry(po, bar, i, max(o, po["stop"]))
                        else:
                            remaining.append(po)
            pending_orders = remaining

        # Evaluate stops, targets, and trailing exits using an explicit
        # OHLC path approximation. Tick-level history is unavailable, so the
        # inferred path is selected by which extreme is closer to the open.
        if open_position is not None:
            static_stop = open_position.get("stop_price")
            target_price = open_position.get("limit_price")
            trail_active_at_open = bool(open_position.get("trail_active"))
            previous_trail_stop = open_position.get("trail_stop_price")
            activation_price = open_position.get("trail_activation_price")
            high_first = abs(o - h) < abs(o - low)

            def _combined_stop() -> float | None:
                candidates = [
                    float(value)
                    for value in (
                        open_position.get("stop_price"),
                        open_position.get("trail_stop_price") if open_position.get("trail_active") else None,
                    )
                    if value is not None
                ]
                return max(candidates) if candidates else None

            def _stop_reason(stop_price: float) -> str:
                assert open_position is not None
                static_value = open_position.get("stop_price")
                trail_value = open_position.get("trail_stop_price") if open_position.get("trail_active") else None
                if trail_value is not None and (
                    static_value is None or float(trail_value) >= float(static_value)
                ):
                    return "Trailing Stop"
                return "Stop Loss"

            def _update_trailing_stop(best_price: float) -> float:
                assert open_position is not None
                prior_best = open_position.get("trail_best_price")
                best = max(float(prior_best) if prior_best is not None else best_price, best_price)
                open_position["trail_best_price"] = best
                offset = float(open_position["trail_offset_price"])
                candidate = math.floor((best - offset) / tick_size + 1e-10) * tick_size
                prior_stop = open_position.get("trail_stop_price")
                next_stop = max(float(prior_stop) if prior_stop is not None else candidate, candidate)
                open_position["trail_stop_price"] = next_stop
                open_position["trail_active"] = True
                return next_stop

            # A gap through an already-active order fills at the open.
            gap_stop = max(
                [float(value) for value in (static_stop, previous_trail_stop if trail_active_at_open else None) if value is not None],
                default=None,
            )
            if gap_stop is not None and o <= gap_stop:
                _fill_exit(
                    f"{_stop_reason(gap_stop)}: {open_position.get('exit_comment', 'Stop Loss')} @ {o:.2f}",
                    bar["timestamp"], bar["timestamp"], bar, i, o,
                )
            elif target_price is not None and o >= float(target_price):
                _fill_exit(
                    f"{open_position.get('exit_comment', 'Take Profit')} @ {o:.2f}",
                    bar["timestamp"], bar["timestamp"], bar, i, o,
                )
            elif open_position is not None:
                activation_reached_at_open = (
                    not trail_active_at_open
                    and activation_price is not None
                    and o >= float(activation_price)
                )
                activation_reached_intrabar = (
                    not trail_active_at_open
                    and not activation_reached_at_open
                    and activation_price is not None
                    and h >= float(activation_price)
                )

                # If the trail was active at the open, or activation is already
                # beyond the open, process its new high before/after the low
                # according to the inferred candle path.
                active_from_open = trail_active_at_open or activation_reached_at_open
                if active_from_open and activation_reached_at_open:
                    open_position["trail_active"] = True
                    open_position["trail_best_price"] = o
                    _update_trailing_stop(o)

                if high_first:
                    if target_price is not None and h >= float(target_price):
                        _fill_exit(
                            f"{open_position.get('exit_comment', 'Take Profit')} @ {float(target_price):.2f}",
                            bar["timestamp"], bar["timestamp"], bar, i, max(o, float(target_price)),
                        )
                    elif open_position is not None:
                        if active_from_open or activation_reached_intrabar:
                            if activation_reached_intrabar:
                                open_position["trail_active"] = True
                                open_position["trail_best_price"] = h
                                _update_trailing_stop(h)
                            else:
                                _update_trailing_stop(h)
                        stop_after_high = _combined_stop()
                        if stop_after_high is not None and low <= stop_after_high:
                            _fill_exit(
                                f"{_stop_reason(stop_after_high)}: {open_position.get('exit_comment', 'Stop Loss')} @ {stop_after_high:.2f}",
                                bar["timestamp"], bar["timestamp"], bar, i, stop_after_high,
                            )
                        elif stop_after_high is None and static_stop is not None and low <= float(static_stop):
                            _fill_exit(
                                f"{open_position.get('exit_comment', 'Stop Loss')} @ {float(static_stop):.2f}",
                                bar["timestamp"], bar["timestamp"], bar, i, float(static_stop),
                            )
                else:
                    # Low-first path: apply stops already active before the high.
                    stop_before_high = _combined_stop()
                    if stop_before_high is not None and low <= stop_before_high:
                        _fill_exit(
                            f"{_stop_reason(stop_before_high)}: {open_position.get('exit_comment', 'Stop Loss')} @ {stop_before_high:.2f}",
                            bar["timestamp"], bar["timestamp"], bar, i, stop_before_high,
                        )
                    elif open_position is not None and target_price is not None and h >= float(target_price):
                        _fill_exit(
                            f"{open_position.get('exit_comment', 'Take Profit')} @ {float(target_price):.2f}",
                            bar["timestamp"], bar["timestamp"], bar, i, max(o, float(target_price)),
                        )
                    elif open_position is not None:
                        # A newly reached activation price happens after this
                        # bar's low; activate and ratchet now for future bars.
                        if activation_reached_intrabar:
                            open_position["trail_active"] = True
                            open_position["trail_best_price"] = h
                            _update_trailing_stop(h)
                        elif active_from_open:
                            _update_trailing_stop(h)


        # Apply input overrides before executing bar statements
        for inp in compiled.inputs:
            nm = inp["name"]
            if nm in inputs_override:
                current_vars[nm] = inputs_override[nm]
            elif nm not in current_vars:
                current_vars[nm] = inp["default"]

        for stmt in compiled.statements:
            _exec_stmt(stmt, i, bar)

        # Record boolean variables as signal flags as well
        for k, val in current_vars.items():
            if isinstance(val, bool):
                signal_flags_by_bar[-1][k] = val
            var_history.setdefault(k, []).append(val)

        # Handle indicator() mapped entry/exit signals
        entry_triggered = False
        exit_triggered = False
        if trading_enabled and compiled.script_type == "indicator" and entry_signal_name and exit_signal_name:
            entry_sig = bool(signal_flags_by_bar[-1].get(entry_signal_name, False))
            exit_sig = bool(signal_flags_by_bar[-1].get(exit_signal_name, False))
            if open_position is None and entry_sig:
                entry_triggered = True
                qty = _resolve_order_qty(None)
                order_obj = {
                    "kind": "ENTRY",
                    "id": "MappedEntry",
                    "quantity": qty,
                    "order_type": "MARKET",
                    "limit": None,
                    "stop": None,
                    "signal_candle_timestamp": bar["timestamp"],
                    "order_timestamp": bar["timestamp"],
                    "reason": f"User-mapped indicator entry '{entry_signal_name}'",
                }
                if process_on_close:
                    _fill_entry(order_obj, bar, i, c)
                else:
                    pending_orders.append(order_obj)
            elif open_position is not None and exit_sig:
                exit_triggered = True
                reason = f"User-mapped indicator exit '{exit_signal_name}'"
                if process_on_close:
                    _fill_exit(reason, bar["timestamp"], bar["timestamp"], bar, i, c)
                else:
                    pending_orders.append(
                        {
                            "kind": "CLOSE",
                            "order_type": "MARKET",
                            "signal_candle_timestamp": bar["timestamp"],
                            "order_timestamp": bar["timestamp"],
                            "reason": reason,
                        }
                    )

        bars_verification.append(
            {
                "timestamp": bar["timestamp"],
                "epoch_sec": bar["epoch_sec"],
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": v,
                "indicators": {
                    k: (round(float(val), 4) if isinstance(val, (int, float)) and not isinstance(val, bool) else val)
                    for k, val in current_vars.items()
                    if not isinstance(val, str)
                },
                "position_status": "LONG" if open_position else "FLAT",
                "entry_signal": entry_triggered,
                "exit_signal": exit_triggered,
            }
        )

    # Unresolved open position at end of data (never invent an exit)
    if open_position is not None:
        closed_trades_count += 1
        trades.append(
            {
                "trade_number": closed_trades_count,
                "instrument_key": meta.get("instrument_key", ""),
                "trading_symbol": meta.get("trading_symbol", ""),
                "option_type": meta.get("option_type", meta.get("instrument_type", "SPOT")),
                "strike_price": meta.get("strike_price"),
                "expiry": meta.get("expiry"),
                "entry_date": open_position["entry_date"],
                "entry_time": open_position["entry_time"],
                "entry_signal_candle": open_position["entry_signal_candle"],
                "entry_order_time": open_position["entry_order_time"],
                "entry_fill_time": open_position["entry_fill_time"],
                "entry_price": round(open_position["entry_price"], 4),
                "exit_date": None,
                "exit_time": None,
                "exit_signal_candle": None,
                "exit_order_time": None,
                "exit_fill_time": None,
                "exit_price": None,
                "quantity": open_position["quantity"],
                "points": None,
                "gross_pnl": None,
                "charges": round(open_position["entry_charges"], 2),
                "net_pnl": None,
                "holding_bars": len(candles) - 1 - open_position["entry_idx"],
                "holding_minutes": None,
                "entry_reason": open_position["entry_reason"],
                "exit_reason": "No valid exit occurred before end of test window",
                "unresolved": True,
            }
        )

    no_trade_reason = None
    if not trades:
        if compiled.script_type == "indicator" and (not entry_signal_name or not exit_signal_name):
            no_trade_reason = "Indicator script draws visual objects/plots and does not define executable entry/exit mappings."
        else:
            no_trade_reason = "Entry condition never became true on the selected instrument and date range."

    return {
        "trades": trades,
        "bars": bars_verification,
        "plots": [{"name": k, "data": v} for k, v in plots_by_name.items()],
        "markers": markers,
        "diagnostics": diags,
        "execution_assumptions": {
            "execution_model": execution_model_used,
            "commission_per_order": commission_per_order,
            "slippage": slippage_price,
            "slippage_source": slippage_source,
            "pyramiding": pyramiding,
            "lot_size": lot_size,
            "tick_size": tick_size,
            "trailing_stop_model": "OHLC-path approximation; no tick-level data",
            "execution_time_budget_seconds": round(max_exec_seconds, 2),
        },
        "no_trade_reason": no_trade_reason,
    }
