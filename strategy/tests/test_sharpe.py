from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.stats.run_ledger import RunLedger
from strategy_core.stats.sharpe import (
    PASS_THRESHOLD,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    probabilistic_sharpe_ratio,
    sharpe_lower_ci,
    sharpe_ratio,
)


@pytest.mark.smoke
def test_sharpe_of_constant_returns_is_zero():
    r = pd.Series([0.001] * 252)
    # Zero std → SR=0 by our convention
    assert sharpe_ratio(r) == 0.0


@pytest.mark.smoke
def test_sharpe_of_normal_iid_matches_analytic():
    rng = np.random.default_rng(0)
    mu, sigma = 0.001, 0.01
    r = pd.Series(rng.normal(mu, sigma, size=10_000))
    expected = mu / sigma * np.sqrt(252)
    sr = sharpe_ratio(r)
    # Standard error of annual Sharpe at this N ~ 0.16; allow 0.25 tolerance
    assert sr == pytest.approx(expected, abs=0.25)


@pytest.mark.smoke
def test_psr_monotone_in_sample_size():
    rng = np.random.default_rng(1)
    short = pd.Series(rng.normal(0.001, 0.01, size=100))
    long = pd.Series(rng.normal(0.001, 0.01, size=10_000))
    psr_short = probabilistic_sharpe_ratio(short)
    psr_long = probabilistic_sharpe_ratio(long)
    assert 0 <= psr_short <= 1
    assert 0 <= psr_long <= 1
    # More observations → more confident → higher PSR (if true Sharpe is positive)
    assert psr_long > psr_short


@pytest.mark.smoke
def test_expected_max_sharpe_increases_with_trials():
    smax_1 = expected_max_sharpe(1, 1000)
    smax_10 = expected_max_sharpe(10, 1000)
    smax_100 = expected_max_sharpe(100, 1000)
    assert smax_1 == 0.0
    assert smax_10 > smax_1
    assert smax_100 > smax_10


@pytest.mark.smoke
def test_dsr_reads_ledger_count(tmp_path: Path):
    ledger = RunLedger(tmp_path / "led.jsonl")
    for _ in range(10):
        ledger.append(
            ledger.make_entry(
                strategy_metadata={"class": "Foo"},
                family_id="foo",
                snapshot_hash="x",
                mode="backtest",
            )
        )
    rng = np.random.default_rng(7)
    r = pd.Series(rng.normal(0.001, 0.01, size=1000))
    result = deflated_sharpe_ratio(r, family_id="foo", ledger=ledger)
    assert result["n_trials_used"] == 10
    assert 0 <= result["dsr"] <= 1
    assert result["expected_max_sr"] > 0


@pytest.mark.smoke
def test_dsr_more_trials_lower_dsr_for_same_returns(tmp_path: Path):
    rng = np.random.default_rng(13)
    r = pd.Series(rng.normal(0.001, 0.01, size=500))
    led_low = RunLedger(tmp_path / "low.jsonl")
    led_high = RunLedger(tmp_path / "high.jsonl")
    for _ in range(2):
        led_low.append(led_low.make_entry(strategy_metadata={"class": "F"}, family_id="f", snapshot_hash="x", mode="backtest"))
    for _ in range(100):
        led_high.append(led_high.make_entry(strategy_metadata={"class": "F"}, family_id="f", snapshot_hash="x", mode="backtest"))
    dsr_low = deflated_sharpe_ratio(r, family_id="f", ledger=led_low)["dsr"]
    dsr_high = deflated_sharpe_ratio(r, family_id="f", ledger=led_high)["dsr"]
    assert dsr_high < dsr_low, "more trials must shrink DSR (the anti-p-hack point)"


@pytest.mark.smoke
def test_lower_ci_below_point_estimate():
    rng = np.random.default_rng(2)
    r = pd.Series(rng.normal(0.001, 0.01, size=500))
    sr = sharpe_ratio(r)
    lci = sharpe_lower_ci(r, confidence=0.95)
    assert lci < sr
