"""
Shared RSI(14) Wilder's RMA calculation engine (Section 3 & Section 16).

Used identically across:
- Live dashboard
- One-minute historical charts
- Generated five-minute historical charts
- Backtest engine
- Manual verification
- Live signal engine
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class RsiPoint:
    rsi: float | None
    avg_gain: float | None
    avg_loss: float | None


def _rsi_from_avgs(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0.0:
        if avg_gain == 0.0:
            return 50.0
        return 100.0
    if avg_gain == 0.0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def calculate_wilder_rsi(closes: Sequence[float], period: int = 14) -> list[float | None]:
    """
    Calculate RSI(period) using Wilder's RMA on closing prices with full float64 precision.
    Returns a list of the same length as `closes`; the first `period` elements (indices 0..period-1)
    are None due to warm-up requirement (minimum `period + 1` closes needed for the first RSI).
    """
    return [pt.rsi for pt in calculate_wilder_rsi_detailed(closes, period=period)]


def calculate_wilder_rsi_detailed(closes: Sequence[float], period: int = 14) -> list[RsiPoint]:
    if period <= 0:
        raise ValueError("RSI period must be positive")
    n = len(closes)
    if n == 0:
        return []
    if n <= period:
        return [RsiPoint(rsi=None, avg_gain=None, avg_loss=None) for _ in range(n)]

    result: list[RsiPoint] = [RsiPoint(rsi=None, avg_gain=None, avg_loss=None) for _ in range(period)]

    gains_sum = 0.0
    losses_sum = 0.0
    for i in range(1, period + 1):
        diff = float(closes[i]) - float(closes[i - 1])
        if diff > 0.0:
            gains_sum += diff
        elif diff < 0.0:
            losses_sum += -diff

    avg_gain = gains_sum / period
    avg_loss = losses_sum / period
    result.append(RsiPoint(rsi=_rsi_from_avgs(avg_gain, avg_loss), avg_gain=avg_gain, avg_loss=avg_loss))

    for i in range(period + 1, n):
        diff = float(closes[i]) - float(closes[i - 1])
        gain = diff if diff > 0.0 else 0.0
        loss = -diff if diff < 0.0 else 0.0
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period
        result.append(RsiPoint(rsi=_rsi_from_avgs(avg_gain, avg_loss), avg_gain=avg_gain, avg_loss=avg_loss))

    return result


class IncrementalWilderRSI:
    """
    Stateful Wilder's RMA RSI(14) calculator for live candle streams.
    Produces values identical to `calculate_wilder_rsi`.
    """

    def __init__(self, period: int = 14) -> None:
        if period <= 0:
            raise ValueError("RSI period must be positive")
        self.period = period
        self._closes: list[float] = []
        self._avg_gain: float | None = None
        self._avg_loss: float | None = None
        self._last_rsi: float | None = None

    @property
    def current_rsi(self) -> float | None:
        return self._last_rsi

    def seed(self, closes: Sequence[float]) -> float | None:
        self._closes = [float(c) for c in closes]
        detailed = calculate_wilder_rsi_detailed(self._closes, period=self.period)
        if detailed and detailed[-1].rsi is not None:
            self._avg_gain = detailed[-1].avg_gain
            self._avg_loss = detailed[-1].avg_loss
            self._last_rsi = detailed[-1].rsi
        else:
            self._avg_gain = None
            self._avg_loss = None
            self._last_rsi = None
        return self._last_rsi

    def update(self, close: float) -> float | None:
        val = float(close)
        self._closes.append(val)
        n = len(self._closes)
        if n <= self.period:
            return None
        if self._avg_gain is None or self._avg_loss is None:
            return self.seed(self._closes)

        diff = val - self._closes[-2]
        gain = diff if diff > 0.0 else 0.0
        loss = -diff if diff < 0.0 else 0.0
        self._avg_gain = ((self._avg_gain * (self.period - 1)) + gain) / self.period
        self._avg_loss = ((self._avg_loss * (self.period - 1)) + loss) / self.period
        self._last_rsi = _rsi_from_avgs(self._avg_gain, self._avg_loss)
        return self._last_rsi
