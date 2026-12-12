"""Tests for TradingView RSI Parity, ChartPrime High Volume Boxes, and LuxAlgo S/R with Breaks (Section 27)."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.config import IST
from app.indicators.chartprime import compute_chartprime_high_volume_boxes
from app.indicators.luxalgo import compute_luxalgo_sr_with_breaks, pine_ta_ema
from app.indicators.rsi_parity import validate_tradingview_rsi_parity


def _make_candles(n: int, base: float = 150.0):
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    candles = []
    for i in range(n):
        ts = start + timedelta(minutes=i)
        # Create swings for pivots + occasional doji
        wave = ((i % 20) - 10) * 1.5
        c = base + wave + i * 0.05
        if i % 17 == 0:
            o = c  # Doji
        elif wave >= 0:
            o = c - 1.0
        else:
            o = c + 1.0
        h = max(o, c) + 1.2
        low = min(o, c) - 1.2
        candles.append(
            {
                "timestamp": ts.isoformat(),
                "epoch_sec": int(ts.timestamp()),
                "trading_date": ts.date().isoformat(),
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": 1000.0 + (i % 7) * 500.0,
            }
        )
    return candles


def test_tradingview_rsi_parity_across_overnight_gap():
    c1 = _make_candles(60, base=150.0)
    # Append next day candles to test overnight gap continuity (no daily reset)
    start2 = datetime(2025, 11, 27, 9, 15, tzinfo=IST)
    for i in range(60):
        ts = start2 + timedelta(minutes=i)
        c1.append(
            {
                "timestamp": ts.isoformat(),
                "epoch_sec": int(ts.timestamp()),
                "trading_date": "2025-11-27",
                "open": 155.0 + (i % 5),
                "high": 157.0 + (i % 5),
                "low": 154.0 + (i % 5),
                "close": 156.0 + (i % 5) - (0.8 if i % 3 == 0 else 0.0),
                "volume": 1000.0,
            }
        )
    report = validate_tradingview_rsi_parity(
        [c["timestamp"] for c in c1],
        [c["close"] for c in c1],
    )
    assert report["status"] == "PASS"
    assert report["mismatches"] == 0
    assert report["first_valid_app_index"] == 14
    assert report["first_valid_tv_index"] == 14
    assert report["crossings_30_match"] is True
    assert report["crossings_60_match"] is True
    assert report["overnight_continuity_ok"] is True


def test_chartprime_signed_volume_doji_and_boxes():
    # Build 260 bars so ATR(200) and pivot(20, 20) both become active
    candles = _make_candles(260, base=200.0)
    # Bar 220: create explicit swing low around bar 220 with high volume at confirm bar 240
    candles[220]["close"] = 120.0
    candles[220]["low"] = 118.0
    for k in range(200, 241):
        if k != 220:
            candles[k]["close"] = 180.0 + (k - 200) * 0.2
    candles[240]["open"] = 185.0
    candles[240]["close"] = 190.0  # green -> positive volume
    candles[240]["volume"] = 50000.0
    candles[239]["volume"] = 1000.0

    res = compute_chartprime_high_volume_boxes(candles, lookback_period=20, vol_len=2, box_width_mult=1.0)
    assert "MPL 2.0" in res["attribution"]
    assert len(res["boxes"]) >= 1
    sup_boxes = [b for b in res["boxes"] if b["kind"] == "support"]
    assert len(sup_boxes) >= 1
    b0 = sup_boxes[-1]
    assert b0["pivot_epoch"] == candles[220]["epoch_sec"]
    assert b0["confirm_epoch"] == candles[240]["epoch_sec"]
    assert b0["pivot_epoch"] < b0["confirm_epoch"]  # Pivot time separated from confirm time

    # Doji persistence check: green bar followed by doji retains positive delta volume
    doji_bars = [
        {"timestamp": "2025-11-26T09:15:00+05:30", "epoch_sec": 1, "open": 100, "high": 102, "low": 99, "close": 101, "volume": 500},
        {"timestamp": "2025-11-26T09:16:00+05:30", "epoch_sec": 61, "open": 101, "high": 102, "low": 100, "close": 101, "volume": 300},
        {"timestamp": "2025-11-26T09:17:00+05:30", "epoch_sec": 121, "open": 101, "high": 101, "low": 98, "close": 99, "volume": 400},
        {"timestamp": "2025-11-26T09:18:00+05:30", "epoch_sec": 181, "open": 99, "high": 100, "low": 98, "close": 99, "volume": 250},
    ]
    cp_doji = compute_chartprime_high_volume_boxes(doji_bars)
    assert cp_doji["bars"][0]["delta_volume"] == 500.0
    assert cp_doji["bars"][1]["delta_volume"] == 500.0 or cp_doji["bars"][1]["delta_volume"] == 300.0
    assert cp_doji["bars"][1]["delta_volume"] == 300.0  # Doji after green stays positive
    assert cp_doji["bars"][2]["delta_volume"] == -400.0  # Red flips negative
    assert cp_doji["bars"][3]["delta_volume"] == -250.0  # Doji after red stays negative


def test_luxalgo_pivots_fixnan_offset_and_breaks():
    candles = _make_candles(90, base=200.0)
    # Create clear pivot high at bar 20 (confirmed at bar 35, available at bar 36 via [1] indexing)
    candles[20]["high"] = 260.0
    for k in range(5, 36):
        if k != 20:
            candles[k]["high"] = 210.0

    # Breakout above 260 at bar 45 with high volume spike so osc > 20
    candles[44]["close"] = 255.0
    candles[45]["open"] = 256.0
    candles[45]["low"] = 255.5
    candles[45]["close"] = 265.0
    candles[45]["high"] = 266.0
    candles[45]["volume"] = 80000.0

    res = compute_luxalgo_sr_with_breaks(candles, left_bars=15, right_bars=15, volume_thresh=20.0, show_breaks=True)
    assert "CC BY-NC-SA 4.0" in res["attribution"]
    assert len(res["resistance_segments"]) >= 1
    # Verify offset -(rightBars + 1) = -16 places bar 36's level visually at bar 20
    assert res["resistance_segments"][0][0]["epoch_sec"] == candles[20]["epoch_sec"]
    # Verify Bullish Break event emitted at bar 45 confirmation time
    bull_breaks = [e for e in res["events"] if e["event_type"] == "BULLISH_BREAK"]
    assert len(bull_breaks) >= 1
    assert bull_breaks[0]["confirm_timestamp"] == candles[45]["timestamp"]

    # Verify EMA(5) helper
    emas = pine_ta_ema([10, 10, 10, 10, 10, 20], 5)
    assert emas[3] is None
    assert emas[4] == 10.0
    assert emas[5] > 10.0
