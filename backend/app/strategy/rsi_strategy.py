"""
Exact RSI(14) 30/60 Options Buying Strategy Rules (Section 3).

No additional indicators, filters, targets, or trailing stops.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EntryEvaluation:
    condition_met: bool
    allowed: bool
    reason: str
    cross_up_30: bool
    is_green: bool
    opposite_blocked: bool
    opposite_missing: bool


@dataclass(frozen=True)
class ExitEvaluation:
    condition_met: bool
    reason: str


def evaluate_entry(
    prev_rsi: float | None,
    curr_rsi: float | None,
    candle_open: float,
    candle_close: float,
    opposite_rsi: float | None,
    is_candle_complete: bool = True,
    nifty_prev_rsi: float | None = None,
    nifty_curr_rsi: float | None = None,
) -> EntryEvaluation:
    """
    Entry occurs when ALL three conditions are met on the same confirmed candle:
    1. prev_rsi <= 30.0
    2. curr_rsi > 30.0
    3. candle_close > candle_open (green candle)
    AND NIFTY spot RSI must also recover from <= 30 to > 30 when NIFTY values are supplied.
    AND PE RSI must NOT be > 60.0 (== 60.0 is allowed; None blocks entry).
    """
    if not is_candle_complete:
        return EntryEvaluation(
            condition_met=False,
            allowed=False,
            reason="Incomplete 5m candle interval excluded from strategy signal generation",
            cross_up_30=False,
            is_green=candle_close > candle_open,
            opposite_blocked=False,
            opposite_missing=opposite_rsi is None,
        )

    if prev_rsi is None or curr_rsi is None:
        return EntryEvaluation(
            condition_met=False,
            allowed=False,
            reason="Insufficient RSI warm-up data",
            cross_up_30=False,
            is_green=candle_close > candle_open,
            opposite_blocked=False,
            opposite_missing=opposite_rsi is None,
        )

    cross_up = prev_rsi <= 30.0 and curr_rsi > 30.0
    is_green = candle_close > candle_open

    if not cross_up:
        return EntryEvaluation(
            condition_met=False,
            allowed=False,
            reason="RSI did not cross from <= 30 to > 30",
            cross_up_30=False,
            is_green=is_green,
            opposite_blocked=False,
            opposite_missing=False,
        )

    # Historical built-in strategy confirms both the underlying NIFTY RSI
    # and the traded CE RSI have recovered above 30 on the same candle.
    # Optional values preserve compatibility with non-backtest callers until
    # their live data pipeline supplies the spot RSI pair.
    if nifty_prev_rsi is not None or nifty_curr_rsi is not None:
        if nifty_prev_rsi is None or nifty_curr_rsi is None:
            return EntryEvaluation(
                condition_met=False,
                allowed=False,
                reason="NIFTY spot RSI is missing at the signal timestamp",
                cross_up_30=True,
                is_green=is_green,
                opposite_blocked=False,
                opposite_missing=False,
            )
        if not (nifty_prev_rsi <= 30.0 and nifty_curr_rsi > 30.0):
            return EntryEvaluation(
                condition_met=False,
                allowed=False,
                reason=f"NIFTY spot RSI did not recover from <= 30 to > 30 (prev={nifty_prev_rsi:.4f}, curr={nifty_curr_rsi:.4f})",
                cross_up_30=True,
                is_green=is_green,
                opposite_blocked=False,
                opposite_missing=False,
            )

    if not is_green:
        return EntryEvaluation(
            condition_met=False,
            allowed=False,
            reason="RSI crossed above 30, but candle was not green (Close <= Open)",
            cross_up_30=True,
            is_green=False,
            opposite_blocked=False,
            opposite_missing=False,
        )

    # All 3 own-option entry conditions satisfied; check opposite option RSI
    if opposite_rsi is None:
        return EntryEvaluation(
            condition_met=True,
            allowed=False,
            reason="Entry blocked: opposite-option RSI is missing, stale, or unavailable",
            cross_up_30=True,
            is_green=True,
            opposite_blocked=True,
            opposite_missing=True,
        )

    if opposite_rsi > 60.0:
        return EntryEvaluation(
            condition_met=True,
            allowed=False,
            reason=f"Entry blocked: opposite-option RSI ({opposite_rsi:.4f}) > 60",
            cross_up_30=True,
            is_green=True,
            opposite_blocked=True,
            opposite_missing=False,
        )

    return EntryEvaluation(
        condition_met=True,
        allowed=True,
        reason=(
            f"Entry allowed: prev_rsi={prev_rsi:.4f} <= 30, curr_rsi={curr_rsi:.4f} > 30, "
            f"green candle ({candle_close:.2f} > {candle_open:.2f}), opposite_rsi={opposite_rsi:.4f} <= 60"
        ),
        cross_up_30=True,
        is_green=True,
        opposite_blocked=False,
        opposite_missing=False,
    )


def evaluate_exit(
    prev_rsi: float | None,
    curr_rsi: float | None,
    is_candle_complete: bool = True,
) -> ExitEvaluation:
    """
    Exit an existing CE or PE position when its own option RSI meets:
    - prev_rsi < 60.0
    - curr_rsi >= 60.0
    Opposite option RSI MUST NOT block an exit.
    """
    if not is_candle_complete:
        return ExitEvaluation(
            condition_met=False,
            reason="Incomplete 5m candle interval excluded from exit signal evaluation",
        )

    if prev_rsi is None or curr_rsi is None:
        return ExitEvaluation(condition_met=False, reason="Insufficient RSI warm-up data")

    if prev_rsi < 60.0 and curr_rsi >= 60.0:
        return ExitEvaluation(
            condition_met=True,
            reason=f"Exit signal: prev_rsi={prev_rsi:.4f} < 60 and curr_rsi={curr_rsi:.4f} >= 60",
        )

    return ExitEvaluation(condition_met=False, reason="Exit condition not met (requires prev_rsi < 60 and curr_rsi >= 60)")
