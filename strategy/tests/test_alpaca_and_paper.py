"""Alpaca adapter tests use a mocked client; paper-runner tests use simulated drift."""
from __future__ import annotations

from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from strategy_core.execution.alpaca_paper import AlpacaConfig, AlpacaPaperBroker
from strategy_core.execution.paper_runner import (
    calibrate_drift_from_curves,
    simulate_drift_calibration,
)


@pytest.mark.smoke
def test_alpaca_config_from_env_returns_none_without_creds(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET", raising=False)
    assert AlpacaConfig.from_env() is None


@pytest.mark.smoke
def test_alpaca_config_from_env_loads_creds(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "fake_key")
    monkeypatch.setenv("ALPACA_API_SECRET", "fake_secret")
    cfg = AlpacaConfig.from_env()
    assert cfg is not None
    assert cfg.paper is True


@pytest.mark.smoke
def test_alpaca_broker_get_account_with_mock_client():
    mock = MagicMock()
    mock.get_account.return_value = MagicMock(
        cash="50000", equity="100000", buying_power="200000", portfolio_value="100000"
    )
    cfg = AlpacaConfig(api_key="x", api_secret="y")
    broker = AlpacaPaperBroker(cfg, client=mock)
    a = broker.get_account()
    assert a["cash"] == 50000.0
    assert a["equity"] == 100000.0


@pytest.mark.smoke
def test_alpaca_broker_submit_order_zero_qty_skips():
    cfg = AlpacaConfig(api_key="x", api_secret="y")
    broker = AlpacaPaperBroker(cfg, client=MagicMock())
    result = broker.submit_order("SPY", 0)
    assert result["skipped"] is True


@pytest.mark.smoke
def test_simulated_drift_produces_realistic_distribution():
    n = 100
    idx = pd.bdate_range("2024-01-02", periods=n)
    expected = pd.Series(100_000 * np.exp(np.linspace(0, 0.1, n)), index=idx)
    paper = simulate_drift_calibration(expected, drift_bps_per_day=15.0, seed=0)
    calib = calibrate_drift_from_curves(expected, paper)
    # Median absolute daily drift should be in roughly the configured range (loose, since 100 obs)
    assert 5 < calib.median_abs_bps < 30, f"median drift {calib.median_abs_bps} bps out of expected range"
    assert calib.suggested_threshold_bps == pytest.approx(2 * calib.median_abs_bps)


@pytest.mark.smoke
def test_simulated_drift_zero_when_no_noise():
    n = 50
    idx = pd.bdate_range("2024-01-02", periods=n)
    expected = pd.Series(100_000 * np.exp(np.linspace(0, 0.1, n)), index=idx)
    paper = simulate_drift_calibration(expected, drift_bps_per_day=0.0, drift_std_bps=0.0, seed=0)
    calib = calibrate_drift_from_curves(expected, paper)
    assert calib.median_abs_bps < 0.001
