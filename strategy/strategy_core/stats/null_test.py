"""Null-strategy baseline.

Generates N random long/flat strategies with the same average exposure as the
observed strategy. Each random strategy's daily returns are computed against the
same asset returns; we collect the Sharpe distribution.

The observed strategy must beat the (1 - alpha)-percentile of the null distribution
to be flagged "real."

Why match exposure: a random 100%-long strategy on a bull market has high Sharpe
just from market drift. Matching the observed strategy's average exposure controls
for that and isolates the strategy's *timing* / *selection* edge.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .sharpe import sharpe_ratio


@dataclass
class NullTestResult:
    observed_sharpe: float
    null_sharpes: list[float]
    null_p95: float
    p_value: float  # fraction of null Sharpes >= observed
    beats_null: bool
    n_simulations: int
    target_exposure: float


def random_strategy_baseline(
    asset_returns: pd.DataFrame,
    *,
    observed_weights: pd.DataFrame,
    n_simulations: int = 500,
    seed: int = 42,
) -> tuple[list[float], float]:
    """Generate N random long/flat weight matrices matched to observed exposure.

    For each simulation:
      - Per ticker, generate a random binary (0/1) series with mean = observed mean exposure for that ticker.
      - Compute simulated returns = sum over tickers of (random_weight[t-1] * asset_return[t])
      - Compute Sharpe of the simulated return series.
    """
    rng = np.random.default_rng(seed)
    target_per_ticker = observed_weights.mean().clip(0.0, 1.0)
    n = len(observed_weights)
    null_sharpes: list[float] = []
    aligned = asset_returns.reindex(observed_weights.index).fillna(0.0)
    for _ in range(n_simulations):
        random_w = pd.DataFrame(
            rng.binomial(1, target_per_ticker.values, size=(n, len(target_per_ticker))).astype(float),
            index=observed_weights.index,
            columns=observed_weights.columns,
        )
        # Apply per-ticker max weight = 1 / max(holdings_per_day) to normalize exposure scale
        # (keep it simple: assume target weight per slot = 1)
        random_w *= target_per_ticker.values  # scale each slot by target mean
        port_ret = (random_w.shift(1).fillna(0.0) * aligned).sum(axis=1)
        sr = sharpe_ratio(port_ret)
        null_sharpes.append(sr)
    target_exposure = float(target_per_ticker.sum())
    return null_sharpes, target_exposure


def null_test(
    strategy_returns: pd.Series,
    asset_returns: pd.DataFrame,
    observed_weights: pd.DataFrame,
    *,
    n_simulations: int = 500,
    seed: int = 42,
    percentile: float = 95.0,
) -> NullTestResult:
    obs_sr = sharpe_ratio(strategy_returns)
    null_sharpes, target_exposure = random_strategy_baseline(
        asset_returns,
        observed_weights=observed_weights,
        n_simulations=n_simulations,
        seed=seed,
    )
    null_arr = np.array(null_sharpes)
    p95 = float(np.percentile(null_arr, percentile))
    p_value = float((null_arr >= obs_sr).mean())
    return NullTestResult(
        observed_sharpe=obs_sr,
        null_sharpes=null_sharpes,
        null_p95=p95,
        p_value=p_value,
        beats_null=obs_sr > p95,
        n_simulations=n_simulations,
        target_exposure=target_exposure,
    )
