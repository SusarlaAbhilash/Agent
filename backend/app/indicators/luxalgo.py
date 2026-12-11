"""
Support and Resistance Levels with Breaks [LuxAlgo]
Licensed under Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0)
https://creativecommons.org/licenses/by-nc-sa/4.0/  © LuxAlgo
Commercial distribution notice: Flag CC BY-NC-SA 4.0 non-commercial / ShareAlike terms before any commercial distribution.

Visual overlay only; does not alter built-in RSI strategy or signals.
Maintains visual plotting offset -(rightBars + 1) separately from actual confirmation timestamp to prevent look-ahead bias.
"""
from __future__ import annotations

from typing import Any, Sequence


def pine_ta_ema(values: Sequence[float], length: int) -> list[float | None]:
    """Exact Pine Script ema(source, length) seeded with SMA of first `length` bars."""
    n = len(values)
    out: list[float | None] = [None] * n
    if length <= 0 or n < length:
        return out
    alpha = 2.0 / (length + 1.0)
    ema_val = sum(float(v) for v in values[:length]) / length
    out[length - 1] = ema_val
    for i in range(length, n):
        ema_val = (alpha * float(values[i])) + ((1.0 - alpha) * ema_val)
        out[i] = ema_val
    return out


def compute_luxalgo_sr_with_breaks(
    candles: Sequence[dict[str, Any]],
    left_bars: int = 15,
    right_bars: int = 15,
    volume_thresh: float = 20.0,
    show_breaks: bool = True,
) -> dict[str, Any]:
    """
    Reproduce LuxAlgo Support and Resistance Levels with Breaks (Pine v4) bar-by-bar.
    Preserves pivothigh(leftBars, rightBars)[1], fixnan(), offset=-(rightBars+1),
    EMA(volume, 5), EMA(volume, 10), Volume Oscillator, Break & Wick labels, and alert events.
    """
    n = len(candles)
    if n == 0:
        return {"resistance_segments": [], "support_segments": [], "markers": [], "events": [], "bars": []}

    opens = [float(c["open"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    closes = [float(c["close"]) for c in candles]
    vols = [float(c.get("volume") or 0.0) for c in candles]

    lb = max(1, left_bars)
    rb = max(1, right_bars)
    offset = rb + 1

    # 1. pivothigh(high, lb, rb) and pivotlow(low, lb, rb) at confirmation bar i
    raw_ph: list[float | None] = [None] * n
    raw_pl: list[float | None] = [None] * n
    for i in range(lb + rb, n):
        p = i - rb
        ph_val = highs[p]
        if all(ph_val >= x for x in highs[p - lb : p]) and all(ph_val > x for x in highs[p + 1 : p + rb + 1]):
            raw_ph[i] = ph_val
        pl_val = lows[p]
        if all(pl_val <= x for x in lows[p - lb : p]) and all(pl_val < x for x in lows[p + 1 : p + rb + 1]):
            raw_pl[i] = pl_val

    # 2. Previous-bar [1] indexing + fixnan()
    high_use_pivot: list[float | None] = [None] * n
    low_use_pivot: list[float | None] = [None] * n
    last_ph: float | None = None
    last_pl: float | None = None
    for i in range(n):
        if i > 0:
            if raw_ph[i - 1] is not None:
                last_ph = raw_ph[i - 1]
            if raw_pl[i - 1] is not None:
                last_pl = raw_pl[i - 1]
        high_use_pivot[i] = last_ph
        low_use_pivot[i] = last_pl

    # 3. Volume Oscillator: short = ema(volume, 5), long = ema(volume, 10), osc = 100 * (short - long) / long
    short_ema = pine_ta_ema(vols, 5)
    long_ema = pine_ta_ema(vols, 10)
    osc_series: list[float | None] = [None] * n
    for i in range(n):
        s_v = short_ema[i]
        l_v = long_ema[i]
        if s_v is not None and l_v is not None and l_v != 0.0:
            osc_series[i] = 100.0 * (s_v - l_v) / l_v

    # 4. Visual plotted lines with offset = -(rightBars + 1), skipping break bars where level changed
    # Note: In Pine, plot(highUsePivot, offset=-(rb+1)) places bar i's value at visual bar (i - (rb+1)).
    res_points: list[dict[str, Any]] = []
    sup_points: list[dict[str, Any]] = []
    for i in range(n):
        vis_idx = i - offset
        if vis_idx < 0:
            continue
        vis_c = candles[vis_idx]
        h_val = high_use_pivot[i]
        h_prev = high_use_pivot[i - 1] if i > 0 else None
        if h_val is not None and (h_prev is None or h_val == h_prev):
            res_points.append({"epoch_sec": vis_c["epoch_sec"], "timestamp": vis_c["timestamp"], "value": h_val})

        l_val = low_use_pivot[i]
        l_prev = low_use_pivot[i - 1] if i > 0 else None
        if l_val is not None and (l_prev is None or l_val == l_prev):
            sup_points.append({"epoch_sec": vis_c["epoch_sec"], "timestamp": vis_c["timestamp"], "value": l_val})

    # Split into contiguous level segments so Lightweight Charts draws clean horizontal levels without diagonal jumps on change
    def _split_segments(pts: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        segs: list[list[dict[str, Any]]] = []
        cur: list[dict[str, Any]] = []
        for p in pts:
            if cur and cur[-1]["value"] != p["value"]:
                segs.append(cur)
                cur = [p]
            else:
                cur.append(p)
        if cur:
            segs.append(cur)
        return segs

    markers: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    bars_out: list[dict[str, Any]] = []

    for i in range(n):
        c = candles[i]
        h_lvl = high_use_pivot[i]
        l_lvl = low_use_pivot[i]
        h_prev = high_use_pivot[i - 1] if i > 0 else None
        l_prev = low_use_pivot[i - 1] if i > 0 else None
        osc = osc_series[i]

        cross_under_low = (
            i > 0 and l_lvl is not None and l_prev is not None and closes[i - 1] >= l_prev and closes[i] < l_lvl
        )
        cross_over_high = (
            i > 0 and h_lvl is not None and h_prev is not None and closes[i - 1] <= h_prev and closes[i] > h_lvl
        )

        # Pine v4 conditions:
        # Bearish Break: crossunder(close, lowUsePivot) and not (open - close < high - open) and osc > volumeThresh
        # Bullish Break: crossover(close, highUsePivot) and not (open - low > close - open) and osc > volumeThresh
        # Bullish Wick:  crossover(close, highUsePivot) and (open - low > close - open)
        # Bearish Wick:  crossunder(close, lowUsePivot) and (open - close < high - open)
        bearish_wick_cond = (opens[i] - closes[i]) < (highs[i] - opens[i])
        bullish_wick_cond = (opens[i] - lows[i]) > (closes[i] - opens[i])
        osc_ok = osc is not None and osc > volume_thresh

        bear_break = bool(show_breaks and cross_under_low and (not bearish_wick_cond) and osc_ok)
        bull_break = bool(show_breaks and cross_over_high and (not bullish_wick_cond) and osc_ok)
        bull_wick = bool(show_breaks and cross_over_high and bullish_wick_cond)
        bear_wick = bool(show_breaks and cross_under_low and bearish_wick_cond)

        pivot_idx = i - offset
        pivot_ts = candles[pivot_idx]["timestamp"] if pivot_idx >= 0 else None

        if bear_break:
            markers.append(
                {
                    "epoch_sec": c["epoch_sec"],
                    "timestamp": c["timestamp"],
                    "position": "aboveBar",
                    "color": "#ef4444",
                    "shape": "arrowDown",
                    "text": "B",
                    "kind": "Bearish Break",
                }
            )
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "BEARISH_BREAK",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )
        if bull_break:
            markers.append(
                {
                    "epoch_sec": c["epoch_sec"],
                    "timestamp": c["timestamp"],
                    "position": "belowBar",
                    "color": "#22c55e",
                    "shape": "arrowUp",
                    "text": "B",
                    "kind": "Bullish Break",
                }
            )
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "BULLISH_BREAK",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )
        if bull_wick:
            markers.append(
                {
                    "epoch_sec": c["epoch_sec"],
                    "timestamp": c["timestamp"],
                    "position": "belowBar",
                    "color": "#22c55e",
                    "shape": "arrowUp",
                    "text": "Bull Wick",
                    "kind": "Bullish Wick",
                }
            )
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "BULLISH_WICK",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )
        if bear_wick:
            markers.append(
                {
                    "epoch_sec": c["epoch_sec"],
                    "timestamp": c["timestamp"],
                    "position": "aboveBar",
                    "color": "#ef4444",
                    "shape": "arrowDown",
                    "text": "Bear Wick",
                    "kind": "Bearish Wick",
                }
            )
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "BEARISH_WICK",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )

        # Alert conditions (without wick exclusion, exact to supplied Pine v4)
        if cross_under_low and osc_ok:
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "ALERT_SUPPORT_BROKEN",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )
        if cross_over_high and osc_ok:
            events.append(
                {
                    "confirm_timestamp": c["timestamp"],
                    "pivot_timestamp": pivot_ts,
                    "event_type": "ALERT_RESISTANCE_BROKEN",
                    "resistance": h_lvl,
                    "support": l_lvl,
                    "osc": round(osc, 2) if osc is not None else None,
                }
            )

        bars_out.append(
            {
                "timestamp": c["timestamp"],
                "epoch_sec": c["epoch_sec"],
                "resistance": h_lvl,
                "support": l_lvl,
                "osc": round(osc, 2) if osc is not None else None,
                "bear_break": bear_break,
                "bull_break": bull_break,
                "bull_wick": bull_wick,
                "bear_wick": bear_wick,
            }
        )

    return {
        "attribution": "Support and Resistance Levels with Breaks [LuxAlgo] — CC BY-NC-SA 4.0 (Non-Commercial / ShareAlike)",
        "resistance_segments": _split_segments(res_points),
        "support_segments": _split_segments(sup_points),
        "markers": markers,
        "events": events,
        "bars": bars_out,
    }
