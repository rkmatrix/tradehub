"""Smoke test for the overfit gotcha strategy.

This test only verifies the gotcha *runs* end-to-end through the engine. The real
validation — that the Phase 4 stats stack flags it as overfit with negative deflated
Sharpe — comes in Phase 4 when the stats stack exists.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.strategy.reference.overfit_gotcha import OverfitGotcha


@pytest.mark.smoke
def test_gotcha_runs_without_error(tmp_cache: Path):
    rng = np.random.default_rng(123)
    n = 800  # > 504 train_window so OOS portion exists
    rets = rng.normal(0.0003, 0.011, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2020-01-02", periods=n)
    df = pd.DataFrame(
        {
            "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
            "Volume": [10_000_000.0] * n, "Dividends": [0.0] * n, "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = tmp_cache / "gotcha_synth"
    snap_dir.mkdir()
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2020-01-01T00:00:00+00:00", "row_counts": {"SPY": n},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    s = OverfitGotcha(train_window=504)
    result = run_backtest(s, SnapshotHandle(snapshot_dir=snap_dir), config=EngineConfig())
    assert s.metadata()["chosen_day"] in range(1, 32)
    assert result.equity_curve.iloc[-1] > 0
    # Gotcha trades infrequently (once per matching day-of-month + close-out next day)
    assert result.n_trades > 0
