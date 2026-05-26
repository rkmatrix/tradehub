from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy_core.stats.regimes import (
    REGIME_NAMES,
    classify_regimes,
    regime_conditional_metrics,
)


@pytest.mark.smoke
def test_classify_regimes_labels_within_expected_set():
    rng = np.random.default_rng(3)
    n = 500
    idx = pd.bdate_range("2022-01-03", periods=n)
    rets = rng.normal(0.0005, 0.012, size=n)
    closes = pd.Series(100.0 * np.exp(np.cumsum(rets)), index=idx)
    labels = classify_regimes(closes, trend_window=50, vol_window=30)
    # Warmup days should be None
    assert labels.iloc[:30].isna().all() or labels.iloc[:30].apply(lambda x: x is None).all()
    valid_labels = [x for x in labels.dropna().unique() if x is not None]
    for v in valid_labels:
        assert v in REGIME_NAMES


@pytest.mark.smoke
def test_regime_gate_fails_when_too_few_days():
    rng = np.random.default_rng(4)
    n = 300
    idx = pd.bdate_range("2023-01-02", periods=n)
    labels = pd.Series(["bull_low_vol"] * 200 + ["bear_high_vol"] * 100, index=idx)
    rets = pd.Series(rng.normal(0.001, 0.01, size=n), index=idx)
    r = regime_conditional_metrics(rets, labels, min_days_per_regime=63, min_passing_regimes=3)
    # Only 2 regimes have any days; can't pass
    assert not r.gate_passed
    assert r.n_with_min_days == 2
