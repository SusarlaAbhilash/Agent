"""TradingView ta.rsi(close, 14) Parity Validation Utility (Section 4)."""
from __future__ import annotations

from typing import Any, Sequence

from app.indicators.rsi import calculate_wilder_rsi


def pine_ta_rma(values: Sequence[float | None], length: int) -> list[float | None]:
    """
    Exact Pine Script ta.rma(source, length) implementation:
    - Skips leading None/na values.
    - Seeds first valid output with SMA of the first `length` valid observations.
    - Subsequent observations: (prev_rma * (length - 1) + current) / length.
    """
    out: list[float | None] = [None] * len(values)
    valid_buf: list[float] = []
    rma: float | None = None

    for i, v in enumerate(values):
        if v is None:
            continue
        fv = float(v)
        if rma is None:
            valid_buf.append(fv)
            if len(valid_buf) == length:
                rma = sum(valid_buf) / length
                out[i] = rma
        else:
            rma = ((rma * (length - 1)) + fv) / length
            out[i] = rma
    return out


def tradingview_reference_rsi(closes: Sequence[float], length: int = 14) -> list[float | None]:
    """Direct translation of TradingView's ta.rsi(close, 14) using pine_ta_rma."""
    n = len(closes)
    if n == 0:
        return []
    gains: list[float | None] = [None] * n
    losses: list[float | None] = [None] * n
    for i in range(1, n):
        ch = float(closes[i]) - float(closes[i - 1])
        gains[i] = ch if ch > 0.0 else 0.0
        losses[i] = -ch if ch < 0.0 else 0.0

    avg_g = pine_ta_rma(gains, length)
    avg_l = pine_ta_rma(losses, length)

    out: list[float | None] = [None] * n
    for i in range(n):
        up = avg_g[i]
        down = avg_l[i]
        if up is None or down is None:
            out[i] = None
        elif down == 0.0:
            out[i] = 50.0 if up == 0.0 else 100.0
        elif up == 0.0:
            out[i] = 0.0
        else:
            out[i] = 100.0 - (100.0 / (1.0 + (up / down)))
    return out


def validate_tradingview_rsi_parity(
    timestamps: Sequence[str],
    closes: Sequence[float],
    tradingview_values: Sequence[float | None] | None = None,
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    """
    Compare application RSI(14) against TradingView ta.rsi(close, 14) values
    (either user-supplied TradingView export values or the Pine reference formula).
    Checks every bar, first valid RSI position, prev/curr RSI, 30/60 crossings, and overnight gaps.
    """
    app_rsi = calculate_wilder_rsi(closes, 14)
    tv_rsi = list(tradingview_values) if tradingview_values is not None else tradingview_reference_rsi(closes, 14)

    first_app = next((i for i, v in enumerate(app_rsi) if v is not None), None)
    first_tv = next((i for i, v in enumerate(tv_rsi) if v is not None), None)

    rows: list[dict[str, Any]] = []
    max_diff = 0.0
    mismatches = 0
    crossings_30_match = True
    crossings_60_match = True
    overnight_continuity_ok = True

    for i in range(len(closes)):
        av = app_rsi[i]
        tv = tv_rsi[i] if i < len(tv_rsi) else None
        if av is None and tv is None:
            diff = 0.0
            status = "PASS"
        elif av is None or tv is None:
            diff = float("inf")
            status = "FAIL"
            mismatches += 1
        else:
            diff = abs(av - tv)
            max_diff = max(max_diff, diff)
            status = "PASS" if diff <= tolerance else "FAIL"
            if status == "FAIL":
                mismatches += 1

        # Crossing checks (30 and 60)
        if i > 0 and av is not None and tv is not None and app_rsi[i - 1] is not None and tv_rsi[i - 1] is not None:
            app_cross_30 = app_rsi[i - 1] <= 30.0 < av
            tv_cross_30 = tv_rsi[i - 1] <= 30.0 < tv
            if app_cross_30 != tv_cross_30:
                crossings_30_match = False

            app_cross_60 = app_rsi[i - 1] < 60.0 <= av
            tv_cross_60 = tv_rsi[i - 1] < 60.0 <= tv
            if app_cross_60 != tv_cross_60:
                crossings_60_match = False

            # Overnight session gap continuity check
            if i < len(timestamps) and timestamps[i][:10] != timestamps[i - 1][:10]:
                if diff > tolerance:
                    overnight_continuity_ok = False

        rows.append(
            {
                "index": i,
                "timestamp": timestamps[i] if i < len(timestamps) else str(i),
                "close": closes[i],
                "tv_value": tv,
                "app_value": av,
                "prev_app_value": app_rsi[i - 1] if i > 0 else None,
                "difference": None if diff == float("inf") else diff,
                "status": status,
            }
        )

    overall_pass = (
        mismatches == 0
        and first_app == first_tv
        and crossings_30_match
        and crossings_60_match
        and overnight_continuity_ok
    )

    return {
        "status": "PASS" if overall_pass else "FAIL",
        "total_bars": len(closes),
        "first_valid_app_index": first_app,
        "first_valid_tv_index": first_tv,
        "mismatches": mismatches,
        "max_difference": None if max_diff == float("inf") else max_diff,
        "crossings_30_match": crossings_30_match,
        "crossings_60_match": crossings_60_match,
        "overnight_continuity_ok": overnight_continuity_ok,
        "rows": rows[-200:],  # Keep response compact while validating all bars
    }
