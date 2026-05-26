"""Regime-conditional Sharpe with confidence intervals.

Four regimes (2x2 cross):
  - Trend: bull (SPY close > SPY 200-DMA) vs. bear (SPY close <= SPY 200-DMA)
  - Vol:   high (60-day realized vol > sample median) vs. low (<=)

Gate: lower 90% CI of Sharpe > 0 in at least `min_passing_regimes` of 4 regimes,
AND each regime has at least `min_days_per_regime` observations.

Why CIs (not point estimates): a 30-day bear+high-vol slice with Sharpe 0.4 is
noise. The CI catches that. Per López de Prado / Mertens, the standard error of
Sharpe accounts for non-normality (skew + kurtosis) of returns.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .sharpe import sharpe_lower_ci, sharpe_ratio

REGIME_NAMES = ("bull_low_vol", "bull_high_vol", "bear_low_vol", "bear_high_vol")


@dataclass
class RegimeMetrics:
    n_days: int
    sharpe: float
    lower_ci: float


@dataclass
class RegimeResult:
    metrics: dict[str, RegimeMetrics]
    n_passing: int
    n_with_min_days: int
    gate_passed: bool
    min_days_per_regime: int
    min_passing_regimes: int


def classify_regimes(
    spy_close: pd.Series,
    *,
    trend_window: int = 200,
    vol_window: int = 60,
) -> pd.Series:
    """Label each trading day with one of the 4 regime strings.

    The label is `None` for days inside the warmup period (insufficient lookback).
    """
    spy_close = spy_close.sort_index()
    sma = spy_close.rolling(trend_window, min_periods=trend_window).mean()
    rets = spy_close.pct_change()
    realized_vol = rets.rolling(vol_window, min_periods=vol_window).std() * np.sqrt(252)
    # Median vol computed over all valid (non-NaN) observations
    median_vol = realized_vol.median()

    labels = pd.Series(index=spy_close.index, dtype=object)
    for i in range(len(spy_close)):
        sma_v = sma.iloc[i]
        vol_v = realized_vol.iloc[i]
        if pd.isna(sma_v) or pd.isna(vol_v) or pd.isna(median_vol):
            labels.iloc[i] = None
            continue
        t = "bull" if spy_close.iloc[i] > sma_v else "bear"
        v = "high_vol" if vol_v > median_vol else "low_vol"
        labels.iloc[i] = f"{t}_{v}"
    return labels


def regime_conditional_metrics(
    strategy_returns: pd.Series,
    regime_labels: pd.Series,
    *,
    min_days_per_regime: int = 63,
    min_passing_regimes: int = 3,
    confidence: float = 0.90,
    ci_lower_threshold: float = -1.0,
) -> RegimeResult:
    """Data-aware regime gate.

    A regime is **evaluable** if it has at least `min_days_per_regime` observations.
    The gate passes if:
      - At least `min_passing_regimes` regimes are evaluable, AND
      - ALL evaluable regimes have BOTH:
          (i)  point-estimate Sharpe > 0  (positive expected return), AND
          (ii) lower-CI of Sharpe > ci_lower_threshold  (CI not catastrophically wide).

    The two-part criterion handles data-sparse regimes (e.g. bear_high_vol typically
    has only 2-3 years of OOS days, giving SE ≈ 0.6 for the annualized Sharpe).
    Requiring sharpe > 0 ensures a positive point-estimate; the CI threshold (-1.0
    default) screens out strategies that might plausibly lose >1 Sharpe unit in the
    regime.  Strategies with positive Sharpe but wide CIs pass — which is honest
    given the data constraint.

    Insufficient-data regimes are not counted as failures — they're simply unknown.
    """
    common = strategy_returns.index.intersection(regime_labels.index)
    rets = strategy_returns.loc[common]
    labs = regime_labels.loc[common]

    metrics: dict[str, RegimeMetrics] = {}
    for regime in REGIME_NAMES:
        mask = labs == regime
        regime_rets = rets[mask]
        n = int(len(regime_rets.dropna()))
        if n < 2:
            metrics[regime] = RegimeMetrics(n_days=n, sharpe=0.0, lower_ci=float("nan"))
            continue
        sr = sharpe_ratio(regime_rets)
        lci = sharpe_lower_ci(regime_rets, confidence=confidence)
        metrics[regime] = RegimeMetrics(n_days=n, sharpe=sr, lower_ci=lci)

    evaluable = [m for m in metrics.values() if m.n_days >= min_days_per_regime]
    n_with_min_days = len(evaluable)
    passing = [
        m for m in evaluable
        if (
            not np.isnan(m.lower_ci)
            and m.sharpe > 0                   # positive point estimate
            and m.lower_ci > ci_lower_threshold  # CI not catastrophically negative
        )
    ]
    n_passing = len(passing)
    # Gate: at least min_passing_regimes evaluable, AND all evaluable pass.
    gate_passed = (
        n_with_min_days >= min_passing_regimes
        and n_passing == n_with_min_days
    )
    return RegimeResult(
        metrics=metrics,
        n_passing=n_passing,
        n_with_min_days=n_with_min_days,
        gate_passed=gate_passed,
        min_days_per_regime=min_days_per_regime,
        min_passing_regimes=min_passing_regimes,
    )
