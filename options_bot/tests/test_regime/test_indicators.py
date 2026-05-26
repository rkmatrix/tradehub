"""Indicator (ADX, EMA, RV) tests on synthetic bar series."""

from __future__ import annotations

from datetime import date, timedelta

from options_bot.brokers.base import EquityBar
from options_bot.regime.detector import (
    TrendDirection,
    compute_adx,
    compute_ema_slope,
    compute_realized_vol,
)


def _bars(closes: list[float]) -> list[EquityBar]:
    out = []
    d = date(2024, 1, 1)
    for i, c in enumerate(closes):
        out.append(EquityBar(
            symbol="TEST", date=d + timedelta(days=i),
            open=c, high=c * 1.005, low=c * 0.995, close=c, volume=1_000_000,
        ))
    return out


def test_ema_slope_uptrend():
    bars = _bars([100 + i * 0.5 for i in range(40)])
    slope, direction = compute_ema_slope(bars, period=20)
    assert direction is TrendDirection.UP
    assert slope > 0


def test_ema_slope_downtrend():
    bars = _bars([200 - i * 0.5 for i in range(40)])
    slope, direction = compute_ema_slope(bars, period=20)
    assert direction is TrendDirection.DOWN
    assert slope < 0


def test_ema_slope_flat():
    bars = _bars([150.0 + (0.1 if i % 2 == 0 else -0.1) for i in range(40)])
    _slope, direction = compute_ema_slope(bars, period=20)
    assert direction is TrendDirection.FLAT


def test_adx_higher_when_trending():
    trending = _bars([100 + i * 1.0 for i in range(40)])
    choppy = _bars([100 + (5 if i % 2 == 0 else -5) for i in range(40)])
    adx_trend = compute_adx(trending, period=14)
    adx_choppy = compute_adx(choppy, period=14)
    assert adx_trend > adx_choppy


def test_realized_vol_zero_for_constant_price():
    bars = _bars([100.0] * 40)
    rv = compute_realized_vol(bars, period=20)
    assert rv == 0.0


def test_realized_vol_positive_for_moving_price():
    import math
    closes = [100 * math.exp(0.01 if i % 3 == 0 else -0.005) for i in range(40)]
    # Walk forward a real product:
    px = [100.0]
    for r in closes[1:]:
        px.append(px[-1] * r / 100.0)
    bars = _bars(px)
    rv = compute_realized_vol(bars, period=20)
    assert rv > 0.0
