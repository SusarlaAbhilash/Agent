"""Exact Entry & Exit Strategy Rule Tests (Section 3 & 23)."""
from __future__ import annotations

from app.strategy.rsi_strategy import evaluate_entry, evaluate_exit


def test_entry_conditions_exact():
    # Valid cross from <= 30 (including exactly 30.0) to > 30 with green candle and opposite <= 60
    ev_exact_30 = evaluate_entry(
        prev_rsi=30.0,
        curr_rsi=30.0001,
        candle_open=132.0,
        candle_close=135.0,
        opposite_rsi=55.0,
    )
    assert ev_exact_30.condition_met is True
    assert ev_exact_30.allowed is True

    # Opposite RSI == 60.0 is ALLOWED
    ev_opp_60 = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=132.0,
        candle_close=135.0,
        opposite_rsi=60.0,
    )
    assert ev_opp_60.condition_met is True
    assert ev_opp_60.allowed is True

    # Opposite RSI > 60.0 is BLOCKED
    ev_opp_gt_60 = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=132.0,
        candle_close=135.0,
        opposite_rsi=60.0001,
    )
    assert ev_opp_gt_60.condition_met is True
    assert ev_opp_gt_60.allowed is False
    assert ev_opp_gt_60.opposite_blocked is True

    # Missing opposite RSI is BLOCKED
    ev_opp_none = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=132.0,
        candle_close=135.0,
        opposite_rsi=None,
    )
    assert ev_opp_none.allowed is False
    assert ev_opp_none.opposite_missing is True

    # Red candle or Doji is BLOCKED
    ev_red = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=135.0,
        candle_close=134.0,
        opposite_rsi=45.0,
    )
    assert ev_red.allowed is False
    assert ev_red.is_green is False

    ev_doji = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=135.0,
        candle_close=135.0,
        opposite_rsi=45.0,
    )
    assert ev_doji.allowed is False

    # Incomplete 5m interval is excluded
    ev_incomplete = evaluate_entry(
        prev_rsi=28.0,
        curr_rsi=32.0,
        candle_open=132.0,
        candle_close=135.0,
        opposite_rsi=45.0,
        is_candle_complete=False,
    )
    assert ev_incomplete.allowed is False


def test_exit_conditions_exact():
    # prev_rsi < 60 and curr_rsi >= 60 (including exactly 60.0)
    ex_exact_60 = evaluate_exit(prev_rsi=59.99, curr_rsi=60.0)
    assert ex_exact_60.condition_met is True

    # Already >= 60 on prev_rsi does not trigger a fresh cross
    ex_already = evaluate_exit(prev_rsi=60.0, curr_rsi=62.0)
    assert ex_already.condition_met is False

    # Below 60 does not exit
    ex_below = evaluate_exit(prev_rsi=55.0, curr_rsi=59.999)
    assert ex_below.condition_met is False


def test_historical_entry_requires_nifty_spot_rsi_recovery_too():
    blocked = evaluate_entry(
        prev_rsi=25.0,
        curr_rsi=35.0,
        candle_open=100.0,
        candle_close=105.0,
        opposite_rsi=55.0,
        nifty_prev_rsi=35.0,
        nifty_curr_rsi=40.0,
    )
    assert blocked.condition_met is False
    assert blocked.allowed is False
    assert "NIFTY spot RSI did not recover" in blocked.reason

    allowed = evaluate_entry(
        prev_rsi=25.0,
        curr_rsi=35.0,
        candle_open=100.0,
        candle_close=105.0,
        opposite_rsi=55.0,
        nifty_prev_rsi=28.0,
        nifty_curr_rsi=32.0,
    )
    assert allowed.condition_met is True
    assert allowed.allowed is True
