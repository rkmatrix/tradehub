"""Regime classifier.

For each symbol, on each scan tick, we compute:
- IV Rank (or RV-percentile proxy during cold start)
- ADX(14) and 20-EMA slope to label "trending vs ranging"
- RV(20) / IV ratio to label "options cheap vs rich"
- Earnings proximity (days until next earnings, or None if unknown)

Output is a Regime label that the decision layer maps to a strategy family.
Sub-scores are returned alongside so the conviction scorer and logger can use them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np

from options_bot.brokers.base import EquityBar
from options_bot.regime.iv_rank import IVRankResult


class Regime(str, Enum):
    LOW_IV_TRENDING = "low_iv_trending"          # → directional debit spreads
    HIGH_IV_RANGING = "high_iv_ranging"          # → iron condors / credit spreads
    HIGH_IV_EVENT = "high_iv_event"              # → long straddle/strangle pre-event
    LOW_IV_RANGING = "low_iv_ranging"            # → calendar spreads
    INDETERMINATE = "indeterminate"              # → skip


class TrendDirection(str, Enum):
    UP = "up"
    DOWN = "down"
    FLAT = "flat"


@dataclass(frozen=True, slots=True)
class RegimeSnapshot:
    symbol: str
    regime: Regime
    iv_rank: float                       # 0..100
    iv_rank_source: str                  # "iv_history" | "rv_proxy" | "insufficient_data"
    adx: float
    ema_slope_pct: float                 # 20-EMA slope as fraction (e.g. 0.003 = 0.3% per day)
    trend_direction: TrendDirection
    rv_20d: float                        # annualized realized vol
    rv_iv_ratio: float | None            # None if iv unknown
    days_to_earnings: int | None
    notes: dict[str, float] = field(default_factory=dict)


def _wilder_ema(values: np.ndarray[Any, Any], n: int) -> np.ndarray[Any, Any]:
    """Wilder's smoothing (RMA): EMA with alpha = 1/n. Used by ADX."""
    out = np.zeros_like(values, dtype=float)
    if len(values) == 0:
        return out
    out[0] = values[0]
    a = 1.0 / n
    for i in range(1, len(values)):
        out[i] = a * values[i] + (1 - a) * out[i - 1]
    return out


def compute_adx(bars: list[EquityBar], period: int = 14) -> float:
    """ADX(14) over closing data. Returns 0.0 if not enough bars."""
    if len(bars) < period + 1:
        return 0.0
    high = np.array([b.high for b in bars], dtype=float)
    low = np.array([b.low for b in bars], dtype=float)
    close = np.array([b.close for b in bars], dtype=float)
    prev_c = np.roll(close, 1)
    prev_h = np.roll(high, 1)
    prev_l = np.roll(low, 1)
    tr = np.maximum.reduce([high - low, np.abs(high - prev_c), np.abs(low - prev_c)])[1:]
    up_move = (high - prev_h)[1:]
    down_move = (prev_l - low)[1:]
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr = _wilder_ema(tr, period)
    plus_di = 100.0 * _wilder_ema(plus_dm, period) / np.where(atr == 0, 1, atr)
    minus_di = 100.0 * _wilder_ema(minus_dm, period) / np.where(atr == 0, 1, atr)
    di_sum = plus_di + minus_di
    dx = 100.0 * np.abs(plus_di - minus_di) / np.where(di_sum == 0, 1, di_sum)
    adx = _wilder_ema(dx, period)
    return float(adx[-1])


def compute_ema_slope(bars: list[EquityBar], period: int = 20) -> tuple[float, TrendDirection]:
    """Slope of N-period EMA expressed as fractional change per day, and direction label."""
    if len(bars) < period + 5:
        return 0.0, TrendDirection.FLAT
    closes = np.array([b.close for b in bars], dtype=float)
    alpha = 2.0 / (period + 1)
    ema = np.zeros_like(closes)
    ema[0] = closes[0]
    for i in range(1, len(closes)):
        ema[i] = alpha * closes[i] + (1 - alpha) * ema[i - 1]
    # Slope = (ema_today - ema_5d_ago) / ema_5d_ago, then per-day.
    recent = ema[-1]
    past = ema[-6]
    if past <= 0:
        return 0.0, TrendDirection.FLAT
    slope = (recent - past) / past / 5.0
    if slope > 0.001:   # >0.1% per day
        direction = TrendDirection.UP
    elif slope < -0.001:
        direction = TrendDirection.DOWN
    else:
        direction = TrendDirection.FLAT
    return float(slope), direction


def compute_realized_vol(bars: list[EquityBar], period: int = 20) -> float:
    """Annualized close-to-close realized volatility over `period` bars. 252 trading days/yr."""
    if len(bars) < period + 1:
        return 0.0
    closes = np.array([b.close for b in bars[-(period + 1):]], dtype=float)
    rets = np.diff(np.log(closes))
    if len(rets) == 0:
        return 0.0
    return float(np.std(rets, ddof=1) * np.sqrt(252.0))


@dataclass(frozen=True, slots=True)
class RegimeInputs:
    """All scalars needed to classify a regime. Lets us test the classification logic
    independently of the bar-crunching code above."""
    iv_rank: float
    adx: float
    days_to_earnings: int | None
    rv_iv_ratio: float | None


def classify(
    inputs: RegimeInputs,
    *,
    adx_threshold: float = 25.0,
    iv_low_max: float = 30.0,
    iv_high_min: float = 70.0,
    earnings_window_days: int = 14,
) -> Regime:
    """Classify regime from scalar inputs. Pure function — easy to unit-test."""
    # Event-driven takes priority: high IV plus earnings within window → event regime.
    if (
        inputs.days_to_earnings is not None
        and 0 <= inputs.days_to_earnings <= earnings_window_days
        and inputs.iv_rank >= iv_high_min
    ):
        return Regime.HIGH_IV_EVENT
    trending = inputs.adx >= adx_threshold
    if inputs.iv_rank >= iv_high_min:
        return Regime.HIGH_IV_RANGING if not trending else Regime.HIGH_IV_EVENT
    if inputs.iv_rank <= iv_low_max:
        return Regime.LOW_IV_TRENDING if trending else Regime.LOW_IV_RANGING
    # Mid-IV: prefer trending bias if ADX is decisive; otherwise stand down.
    if trending:
        return Regime.LOW_IV_TRENDING
    return Regime.INDETERMINATE


def build_snapshot(
    symbol: str,
    bars: list[EquityBar],
    iv_rank_result: IVRankResult,
    current_iv: float | None,
    days_to_earnings: int | None,
    *,
    adx_period: int = 14,
    ema_period: int = 20,
    rv_period: int = 20,
    earnings_window_days: int = 14,
) -> RegimeSnapshot:
    """Build the snapshot end-to-end from bars + IV rank + earnings proximity."""
    adx = compute_adx(bars, period=adx_period)
    slope_pct, direction = compute_ema_slope(bars, period=ema_period)
    rv = compute_realized_vol(bars, period=rv_period)
    ratio: float | None = (rv / current_iv) if (current_iv is not None and current_iv > 0) else None
    regime = classify(
        RegimeInputs(
            iv_rank=iv_rank_result.rank,
            adx=adx,
            days_to_earnings=days_to_earnings,
            rv_iv_ratio=ratio,
        ),
        earnings_window_days=earnings_window_days,
    )
    return RegimeSnapshot(
        symbol=symbol,
        regime=regime,
        iv_rank=iv_rank_result.rank,
        iv_rank_source=iv_rank_result.source,
        adx=adx,
        ema_slope_pct=slope_pct,
        trend_direction=direction,
        rv_20d=rv,
        rv_iv_ratio=ratio,
        days_to_earnings=days_to_earnings,
        notes={"iv_history_days_used": float(iv_rank_result.days_used)},
    )
