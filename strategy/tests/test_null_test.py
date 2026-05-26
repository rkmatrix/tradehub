from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy_core.stats.null_test import null_test


@pytest.mark.smoke
def test_random_strategy_does_not_beat_null():
    rng = np.random.default_rng(8)
    n, k = 500, 5
    asset_returns = pd.DataFrame(rng.normal(0.0005, 0.012, size=(n, k)), columns=list("ABCDE"))
    asset_returns.index = pd.bdate_range("2022-01-03", periods=n)
    # Observed strategy: random, same target exposure
    weights = pd.DataFrame(rng.binomial(1, 0.5, size=(n, k)).astype(float), index=asset_returns.index, columns=asset_returns.columns)
    strategy_returns = (weights.shift(1).fillna(0.0) * asset_returns).sum(axis=1)
    r = null_test(strategy_returns, asset_returns, weights, n_simulations=200, seed=99)
    # A truly random strategy should NOT beat the 95th percentile of random strategies
    assert not r.beats_null, f"Random strategy unexpectedly beat null at p={r.p_value:.3f}"
