"""RSI(14) Wilder RMA unit tests (Section 23)."""
from __future__ import annotations

import pytest

from app.indicators.rsi import IncrementalWilderRSI, calculate_wilder_rsi


def test_rsi_warmup_and_exact_wilder_values():
    # Hand-verified deterministic 17-close series
    closes = [
        100.0, 102.0, 101.0, 103.0, 105.0, 104.0, 106.0, 108.0,
        107.0, 109.0, 111.0, 110.0, 112.0, 114.0, 113.0,  # 15 closes -> first RSI at idx 14
        115.0, 112.0,
    ]
    rsis = calculate_wilder_rsi(closes, 14)
    assert len(rsis) == len(closes)
    assert all(r is None for r in rsis[:14])

    # Manual calculation for first 14 diffs:
    # +2, -1, +2, +2, -1, +2, +2, -1, +2, +2, -1, +2, +2, -1
    # gains = 9*2 = 18 -> avg_gain = 18/14
    # losses = 5*1 = 5 -> avg_loss = 5/14
    avg_g = 18.0 / 14.0
    avg_l = 5.0 / 14.0
    expected_14 = 100.0 - (100.0 / (1.0 + (avg_g / avg_l)))
    assert rsis[14] == pytest.approx(expected_14, rel=1e-12)

    # idx 15: +2
    avg_g = (avg_g * 13.0 + 2.0) / 14.0
    avg_l = (avg_l * 13.0 + 0.0) / 14.0
    expected_15 = 100.0 - (100.0 / (1.0 + (avg_g / avg_l)))
    assert rsis[15] == pytest.approx(expected_15, rel=1e-12)

    # idx 16: -3
    avg_g = (avg_g * 13.0 + 0.0) / 14.0
    avg_l = (avg_l * 13.0 + 3.0) / 14.0
    expected_16 = 100.0 - (100.0 / (1.0 + (avg_g / avg_l)))
    assert rsis[16] == pytest.approx(expected_16, rel=1e-12)


def test_rsi_zero_loss_and_zero_gain_and_insufficient_data():
    assert all(r is None for r in calculate_wilder_rsi([100.0 + i for i in range(14)], 14))

    all_up = calculate_wilder_rsi([100.0 + i for i in range(16)], 14)
    assert all_up[14] == 100.0
    assert all_up[15] == 100.0

    all_down = calculate_wilder_rsi([200.0 - i for i in range(16)], 14)
    assert all_down[14] == 0.0
    assert all_down[15] == 0.0

    flat = calculate_wilder_rsi([100.0 for _ in range(16)], 14)
    assert flat[14] == 50.0


def test_incremental_rsi_parity_with_batch():
    closes = [150.0 + ((i * 7) % 11) - 4.0 + i * 0.25 for i in range(45)]
    batch = calculate_wilder_rsi(closes, 14)
    inc = IncrementalWilderRSI(14)
    streamed = [inc.update(c) for c in closes]
    for b, s in zip(batch, streamed):
        if b is None:
            assert s is None
        else:
            assert s == pytest.approx(b, rel=1e-12)
