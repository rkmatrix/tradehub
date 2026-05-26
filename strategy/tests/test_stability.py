from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy_core.stats.stability import parameter_stability


@pytest.mark.smoke
def test_stable_strategy_passes():
    # Run-with-params returns the same Series regardless of params → perfectly stable
    rng = np.random.default_rng(5)
    base_rets = pd.Series(rng.normal(0.002, 0.01, size=500))

    def run_with_params(_p):
        return base_rets

    r = parameter_stability(
        base_rets,
        baseline_params={"lookback": 100, "skip": 21},
        run_with_params=run_with_params,
        perturb_pct=0.10,
    )
    assert r.stable
    assert r.failure_reasons == []
    assert "lookback" in r.perturbed
    assert "skip" in r.perturbed


@pytest.mark.smoke
def test_unstable_strategy_flagged():
    rng = np.random.default_rng(6)
    base_rets = pd.Series(rng.normal(0.002, 0.01, size=500))

    def run_with_params(p):
        # Sharpe collapses on any perturbation
        if p["lookback"] != 100 or p["skip"] != 21:
            return pd.Series(rng.normal(0.0, 0.02, size=500))
        return base_rets

    r = parameter_stability(
        base_rets,
        baseline_params={"lookback": 100, "skip": 21},
        run_with_params=run_with_params,
        perturb_pct=0.10,
        collapse_threshold=0.5,
    )
    assert not r.stable
    assert len(r.failure_reasons) >= 1
