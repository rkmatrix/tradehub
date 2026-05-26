"""Synthetic broker + reconciliation must produce ~0 bps drift vs the engine.

This is the accounting-math sanity check: if the engine produces equity curve E and
the synthetic broker, fed the engine's trade log + price panel, produces curve S,
then E and S should be byte-identical (or nearly so up to floating-point error).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.execution.reconciliation import reconcile
from strategy_core.execution.synthetic_broker import SyntheticBroker
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY


def _make_synthetic_snapshot(cache: Path, n: int = 60) -> SnapshotHandle:
    rng = np.random.default_rng(7)
    rets = rng.normal(0.0005, 0.012, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2024-01-02", periods=n)
    df = pd.DataFrame(
        {
            "Open": closes,
            "High": closes * 1.005,
            "Low": closes * 0.995,
            "Close": closes,
            "Volume": [1_000_000.0] * n,
            "Dividends": [0.0] * n,
            "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = cache / "synth_recon"
    snap_dir.mkdir()
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2024-01-01T00:00:00+00:00", "row_counts": {"SPY": n},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_synthetic_reconciliation_zero_drift(tmp_cache: Path):
    snapshot = _make_synthetic_snapshot(tmp_cache)
    cfg = EngineConfig(initial_capital=100_000.0)
    result = run_backtest(BuyAndHoldSPY(), snapshot, config=cfg)
    assert result.n_trades == 1

    price_panel = snapshot.get_close_panel(adjusted=True)
    broker = SyntheticBroker(initial_capital=cfg.initial_capital, universe=BuyAndHoldSPY.UNIVERSE)
    synth_equity = broker.replay(result.trades, price_panel)

    r = reconcile(result.equity_curve, synth_equity, threshold_bps=0.01)
    # Must be near-zero; permit tiny float noise
    assert r.median_abs_bps < 0.001, f"median {r.median_abs_bps} bps — accounting math broken"
    assert r.max_abs_bps < 0.05, f"max {r.max_abs_bps} bps — accounting math broken"
    assert r.is_passing(), f"breaches: {r.breach_dates}"
