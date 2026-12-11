"""
Support and Resistance (High Volume Boxes) [ChartPrime]
Original Pine Script™ v5 code is subject to the Mozilla Public License 2.0 (https://mozilla.org/MPL/2.0/)
© ChartPrime — Attribution and MPL 2.0 notice preserved.

Visual overlay only; does not alter built-in RSI strategy or signals.
Records pivot_timestamp separately from confirm_timestamp to guarantee zero look-ahead bias.
"""
from __future__ import annotations

from typing import Any, Sequence

from app.indicators.rsi_parity import pine_ta_rma


def _crossover(a_prev: float | None, a_curr: float | None, b_prev: float | None, b_curr: float | None) -> bool:
    if a_prev is None or a_curr is None or b_prev is None or b_curr is None:
        return False
    return a_prev <= b_prev and a_curr > b_curr


def _crossunder(a_prev: float | None, a_curr: float | None, b_prev: float | None, b_curr: float | None) -> bool:
    if a_prev is None or a_curr is None or b_prev is None or b_curr is None:
        return False
    return a_prev >= b_prev and a_curr < b_curr


def compute_chartprime_high_volume_boxes(
    candles: Sequence[dict[str, Any]],
    lookback_period: int = 20,
    vol_len: int = 2,
    box_width_mult: float = 1.0,
) -> dict[str, Any]:
    """
    Reproduce ChartPrime Support and Resistance (High Volume Boxes) bar-by-bar.
    Returns boxes, markers, events, and per-bar level snapshots.
    """
    n = len(candles)
    if n == 0:
        return {"boxes": [], "markers": [], "events": [], "bars": []}

    opens = [float(c["open"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    closes = [float(c["close"]) for c in candles]
    vols = [float(c.get("volume") or 0.0) for c in candles]

    # 1. Signed delta volume with persistent isBuyVolume state on doji
    is_buy_volume = True
    delta_vols: list[float] = []
    for i in range(n):
        if closes[i] > opens[i]:
            is_buy_volume = True
        elif closes[i] < opens[i]:
            is_buy_volume = False
        delta_vols.append(vols[i] if is_buy_volume else -vols[i])

    # 2. vol_hi and vol_lo over vol_len
    scaled_vols = [dv / 2.5 for dv in delta_vols]
    vol_hi_series: list[float | None] = [None] * n
    vol_lo_series: list[float | None] = [None] * n
    v_len = max(1, vol_len)
    for i in range(n):
        if i + 1 >= v_len:
            win = scaled_vols[i - v_len + 1 : i + 1]
            vol_hi_series[i] = max(win)
            vol_lo_series[i] = min(win)

    # 3. ATR(200) via Pine ta.tr + ta.rma(200)
    tr_series: list[float | None] = [None] * n
    for i in range(n):
        if i == 0:
            tr_series[i] = highs[0] - lows[0]
        else:
            tr_series[i] = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
    atr_series = pine_ta_rma(tr_series, 200)

    # 4. Pivot highs and pivot lows on close with lookback_period left & right
    lb = max(1, lookback_period)
    pivot_highs: list[float | None] = [None] * n
    pivot_lows: list[float | None] = [None] * n
    for i in range(2 * lb, n):
        p = i - lb
        val = closes[p]
        left_slice = closes[p - lb : p]
        right_slice = closes[p + 1 : p + lb + 1]
        if all(val >= x for x in left_slice) and all(val > x for x in right_slice):
            pivot_highs[i] = val
        if all(val <= x for x in left_slice) and all(val < x for x in right_slice):
            pivot_lows[i] = val

    # 5. State machine across bars
    support_level: float | None = None
    support_level_1: float | None = None
    resistance_level: float | None = None
    resistance_level_1: float | None = None

    prev_support_level: float | None = None
    prev_support_level_1: float | None = None
    prev_resistance_level: float | None = None
    prev_resistance_level_1: float | None = None

    sup_box: dict[str, Any] | None = None
    res_box: dict[str, Any] | None = None
    sup_base_color: str = "rgba(34, 197, 94, 0.35)"
    res_base_color: str = "rgba(239, 68, 68, 0.35)"

    res_is_sup: bool | None = None
    sup_is_res: bool | None = None
    prev_res_is_sup: bool | None = None
    prev_sup_is_res: bool | None = None

    boxes: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    bars_out: list[dict[str, Any]] = []

    for i in range(n):
        c = candles[i]
        vol = delta_vols[i]
        vol_hi = vol_hi_series[i]
        vol_lo = vol_lo_series[i]
        atr = atr_series[i]
        withd = (atr * box_width_mult) if atr is not None else None

        # Support creation
        if pivot_lows[i] is not None and vol_hi is not None and vol > vol_hi and withd is not None:
            p_idx = i - lb
            support_level = pivot_lows[i]
            support_level_1 = support_level - withd
            max_vol_25 = max(delta_vols[max(0, i - 24) : i + 1])
            ratio = max(0.05, min(0.7, (vol / max_vol_25) * 0.7)) if max_vol_25 > 0 else 0.3
            sup_base_color = f"rgba(34, 197, 94, {ratio:.2f})"
            sup_box = {
                "id": f"cp_sup_{i}",
                "kind": "support",
                "pivot_index": p_idx,
                "pivot_timestamp": candles[p_idx]["timestamp"],
                "pivot_epoch": candles[p_idx]["epoch_sec"],
                "confirm_index": i,
                "confirm_timestamp": c["timestamp"],
                "confirm_epoch": c["epoch_sec"],
                "right_epoch": c["epoch_sec"],
                "top": support_level,
                "bottom": support_level_1,
                "border_color": "#22c55e",
                "border_style": "solid",
                "bgcolor": sup_base_color,
                "text": f"Vol: {round(vol, 2)}",
                "vol": round(vol, 2),
            }
            boxes.append(sup_box)
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": candles[p_idx]["timestamp"],
                    "event_type": "SUPPORT_BOX",
                    "level": support_level,
                    "level_1": support_level_1,
                    "volume_delta": round(vol, 2),
                    "box_state": "support_active",
                }
            )

        # Resistance creation
        if pivot_highs[i] is not None and vol_lo is not None and vol < vol_lo and withd is not None:
            p_idx = i - lb
            resistance_level = pivot_highs[i]
            resistance_level_1 = resistance_level + withd
            min_vol_25 = min(delta_vols[max(0, i - 24) : i + 1])
            ratio = max(0.05, min(0.7, (vol / min_vol_25) * 0.7)) if min_vol_25 < 0 else 0.3
            res_base_color = f"rgba(239, 68, 68, {ratio:.2f})"
            res_box = {
                "id": f"cp_res_{i}",
                "kind": "resistance",
                "pivot_index": p_idx,
                "pivot_timestamp": candles[p_idx]["timestamp"],
                "pivot_epoch": candles[p_idx]["epoch_sec"],
                "confirm_index": i,
                "confirm_timestamp": c["timestamp"],
                "confirm_epoch": c["epoch_sec"],
                "right_epoch": c["epoch_sec"],
                "top": resistance_level_1,
                "bottom": resistance_level,
                "border_color": "#ef4444",
                "border_style": "solid",
                "bgcolor": res_base_color,
                "text": f"Vol: {round(vol, 2)}",
                "vol": round(vol, 2),
            }
            boxes.append(res_box)
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": candles[p_idx]["timestamp"],
                    "event_type": "RESISTANCE_BOX",
                    "level": resistance_level,
                    "level_1": resistance_level_1,
                    "volume_delta": round(vol, 2),
                    "box_state": "resistance_active",
                }
            )

        # Extend active boxes (guard against None)
        if sup_box is not None:
            sup_box["right_epoch"] = c["epoch_sec"]
        if res_box is not None:
            res_box["right_epoch"] = c["epoch_sec"]

        # Breakout & hold conditions
        prev_low = lows[i - 1] if i > 0 else None
        prev_high = highs[i - 1] if i > 0 else None

        brekout_res = _crossover(prev_low, lows[i], prev_resistance_level_1, resistance_level_1)
        res_holds = _crossunder(prev_high, highs[i], prev_resistance_level, resistance_level)
        sup_holds = _crossover(prev_low, lows[i], prev_support_level, support_level)
        brekout_sup = _crossunder(prev_high, highs[i], prev_support_level_1, support_level_1)

        if brekout_sup and sup_box is not None:
            sup_box["bgcolor"] = "rgba(239, 68, 68, 0.2)"
            sup_box["border_color"] = "#ef4444"
            sup_box["border_style"] = "dashed"
        if sup_holds and sup_box is not None:
            sup_box["bgcolor"] = sup_base_color
            sup_box["border_color"] = "#22c55e"
            sup_box["border_style"] = "solid"
        if brekout_res and res_box is not None:
            res_box["bgcolor"] = "rgba(34, 197, 94, 0.2)"
            res_box["border_color"] = "#22c55e"
            res_box["border_style"] = "dashed"
        if res_holds and res_box is not None:
            res_box["bgcolor"] = res_base_color
            res_box["border_color"] = "#ef4444"
            res_box["border_style"] = "solid"

        if brekout_res:
            res_is_sup = True
        elif res_holds:
            res_is_sup = False

        if brekout_sup:
            sup_is_res = True
        elif sup_holds:
            sup_is_res = False

        # Markers & labels (offset = -1 on diamonds & bar_index[1] on labels in original Pine)
        if i > 0:
            if res_holds:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "aboveBar",
                        "color": "#e92929",
                        "shape": "circle",
                        "text": "◆",
                        "kind": "Resistance Holds",
                    }
                )
            if sup_holds:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "belowBar",
                        "color": "#20ca26",
                        "shape": "circle",
                        "text": "◆",
                        "kind": "Support Holds",
                    }
                )
            if brekout_res and prev_res_is_sup:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "belowBar",
                        "color": "#20ca26",
                        "shape": "circle",
                        "text": "◆",
                        "kind": "Resistance as Support Holds",
                    }
                )
            if brekout_sup and prev_sup_is_res:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "aboveBar",
                        "color": "#e92929",
                        "shape": "circle",
                        "text": "◆",
                        "kind": "Support as Resistance Holds",
                    }
                )
            if brekout_sup and not prev_sup_is_res:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "aboveBar",
                        "color": "#7e1e1e",
                        "shape": "arrowDown",
                        "text": "Break Sup",
                        "kind": "Break Sup",
                    }
                )
                events.append(
                    {
                        "confirm_timestamp": c["timestamp"],
                        "pivot_timestamp": candles[i - 1]["timestamp"],
                        "event_type": "BREAK_SUP",
                        "level": prev_support_level,
                        "level_1": prev_support_level_1,
                        "volume_delta": round(vol, 2),
                        "box_state": "broken_support",
                    }
                )
            if brekout_res and not prev_res_is_sup:
                markers.append(
                    {
                        "epoch_sec": candles[i - 1]["epoch_sec"],
                        "timestamp": candles[i - 1]["timestamp"],
                        "position": "belowBar",
                        "color": "#2b6d2d",
                        "shape": "arrowUp",
                        "text": "Break Res",
                        "kind": "Break Res",
                    }
                )
                events.append(
                    {
                        "confirm_timestamp": c["timestamp"],
                        "pivot_timestamp": candles[i - 1]["timestamp"],
                        "event_type": "BREAK_RES",
                        "level": prev_resistance_level,
                        "level_1": prev_resistance_level_1,
                        "volume_delta": round(vol, 2),
                        "box_state": "broken_resistance",
                    }
                )

        bars_out.append(
            {
                "timestamp": c["timestamp"],
                "epoch_sec": c["epoch_sec"],
                "delta_volume": round(vol, 2),
                "support_level": support_level,
                "support_level_1": support_level_1,
                "resistance_level": resistance_level,
                "resistance_level_1": resistance_level_1,
                "brekout_res": brekout_res,
                "res_holds": res_holds,
                "sup_holds": sup_holds,
                "brekout_sup": brekout_sup,
            }
        )

        prev_support_level = support_level
        prev_support_level_1 = support_level_1
        prev_resistance_level = resistance_level
        prev_resistance_level_1 = resistance_level_1
        prev_res_is_sup = res_is_sup
        prev_sup_is_res = sup_is_res

    return {
        "attribution": "Support and Resistance (High Volume Boxes) [ChartPrime] — MPL 2.0",
        "boxes": boxes[-50:],  # Respect max_boxes_count = 50
        "markers": markers,
        "events": events,
        "bars": bars_out,
    }
