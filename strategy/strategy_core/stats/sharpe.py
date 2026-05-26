"""Sharpe family: raw, probabilistic, deflated.

References:
  - Bailey & López de Prado, "The Sharpe Ratio Efficient Frontier" (2012) — PSR
  - Bailey & López de Prado, "The Deflated Sharpe Ratio" (2014)

Returns are assumed to be daily; annualization defaults to 252 trading days. The
deflated Sharpe pulls N (trial count) from the run-ledger by default — callers
should NOT supply N directly. The whole point of the ledger is that the count
can't be laundered.

DSR interpretation:
  - DSR ≥ 0.95 → "passes": the observed Sharpe is unlikely to be the max of N
    random Sharpes.
  - DSR < 0.95 → "fails": observed Sharpe is consistent with what you'd expect to
    find by p-hacking N trials.
  - DSR ≈ 0.5 → no information.
  - DSR very low → observed Sharpe is BELOW what random p-hacking would deliver
    (worse than overfit-noise).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from .run_ledger import RunLedger

DEFAULT_ANNUALIZATION = 252
EULER_MASCHERONI = 0.5772156649
PASS_THRESHOLD = 0.95


def _clean_returns(returns: pd.Series) -> np.ndarray:
    arr = np.asarray(returns.dropna(), dtype=float)
    return arr


def sharpe_ratio(
    returns: pd.Series,
    *,
    risk_free_rate: float = 0.0,
    annualization: int = DEFAULT_ANNUALIZATION,
) -> float:
    arr = _clean_returns(returns)
    if len(arr) < 2:
        return 0.0
    excess = arr - risk_free_rate / annualization
    std = excess.std(ddof=1)
    if std <= 1e-12 or not np.isfinite(std):
        return 0.0
    return float(excess.mean() / std * np.sqrt(annualization))


def probabilistic_sharpe_ratio(
    returns: pd.Series,
    *,
    benchmark_sr_annual: float = 0.0,
    annualization: int = DEFAULT_ANNUALIZATION,
) -> float:
    """PSR: probability that the *true* Sharpe exceeds `benchmark_sr_annual`."""
    arr = _clean_returns(returns)
    if len(arr) < 4:
        return 0.0
    sr_annual = sharpe_ratio(returns, annualization=annualization)
    sr_period = sr_annual / np.sqrt(annualization)
    bench_period = benchmark_sr_annual / np.sqrt(annualization)
    n = len(arr)
    skew = float(stats.skew(arr, bias=False)) if n > 2 else 0.0
    excess_kurt = float(stats.kurtosis(arr, fisher=True, bias=False)) if n > 3 else 0.0
    denom_sq = 1.0 - skew * sr_period + (excess_kurt / 4.0) * sr_period**2
    if denom_sq <= 0:
        denom_sq = 1e-9
    denom = np.sqrt(denom_sq)
    z = (sr_period - bench_period) * np.sqrt(max(n - 1, 1)) / denom
    return float(stats.norm.cdf(z))


def expected_max_sharpe(
    n_trials: int,
    n_observations: int,
    *,
    annualization: int = DEFAULT_ANNUALIZATION,
) -> float:
    """Expected max-of-N Sharpe under H0 of zero true Sharpe (annualized).

    Uses Bailey & López de Prado's approximation. Variance of Sharpe estimates is
    approximated as 1/T (asymptotic variance under null).
    """
    n_trials = max(int(n_trials), 1)
    if n_trials == 1:
        return 0.0
    period_var = 1.0 / max(n_observations, 1)
    # ((1-γ) Φ^-1(1-1/N) + γ Φ^-1(1-1/(N*e)))
    term1 = (1.0 - EULER_MASCHERONI) * stats.norm.ppf(max(1 - 1.0 / n_trials, 1e-9))
    term2 = EULER_MASCHERONI * stats.norm.ppf(max(1 - 1.0 / (n_trials * np.e), 1e-9))
    sr_max_period = np.sqrt(period_var) * (term1 + term2)
    return float(sr_max_period * np.sqrt(annualization))


def deflated_sharpe_ratio(
    returns: pd.Series,
    *,
    family_id: str | None = None,
    n_trials: int | None = None,
    ledger: RunLedger | None = None,
    annualization: int = DEFAULT_ANNUALIZATION,
) -> dict:
    """Deflated Sharpe per Bailey & López de Prado.

    Either `n_trials` is supplied directly OR `family_id` is supplied and the trial
    count is read from `ledger` (default: project run-ledger). The latter is the
    intended path — supplying n_trials directly is a smell.

    Returns a dict with: sr, psr, dsr, n_trials_used, expected_max_sr.
    """
    arr = _clean_returns(returns)
    if n_trials is None:
        if family_id is None:
            raise ValueError("Must supply either n_trials or family_id")
        led = ledger or RunLedger()
        n_trials = led.count_trials_for_family(family_id)
        if n_trials < 1:
            n_trials = 1
    sr = sharpe_ratio(returns, annualization=annualization)
    sr_max = expected_max_sharpe(n_trials, len(arr), annualization=annualization)
    psr = probabilistic_sharpe_ratio(returns, benchmark_sr_annual=0.0, annualization=annualization)
    dsr = probabilistic_sharpe_ratio(returns, benchmark_sr_annual=sr_max, annualization=annualization)
    return {
        "sr": sr,
        "psr": psr,
        "dsr": dsr,
        "expected_max_sr": sr_max,
        "deflated_value": float(sr - sr_max),  # "negative" iff observed SR below deflated threshold
        "n_trials_used": int(n_trials),
        "n_observations": int(len(arr)),
    }


def sharpe_lower_ci(
    returns: pd.Series,
    *,
    confidence: float = 0.95,
    annualization: int = DEFAULT_ANNUALIZATION,
) -> float:
    """Lower bound of the annualized Sharpe at given confidence level.

    Uses the asymptotic variance with higher-moment correction (Mertens, 2002).
    """
    arr = _clean_returns(returns)
    if len(arr) < 4:
        return 0.0
    sr_annual = sharpe_ratio(returns, annualization=annualization)
    sr_period = sr_annual / np.sqrt(annualization)
    n = len(arr)
    skew = float(stats.skew(arr, bias=False))
    excess_kurt = float(stats.kurtosis(arr, fisher=True, bias=False))
    var_sr_period = (1.0 - skew * sr_period + (excess_kurt / 4.0) * sr_period**2) / max(n - 1, 1)
    if var_sr_period <= 0:
        var_sr_period = 1e-9
    se = np.sqrt(var_sr_period) * np.sqrt(annualization)
    alpha = 1 - confidence
    z = stats.norm.ppf(1 - alpha / 2)
    return float(sr_annual - z * se)
