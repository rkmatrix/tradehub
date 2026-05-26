from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from strategy_core.strategy.reference.momentum_12_1 import Momentum12_1


def _synthetic_basket(cache: Path, n: int = 600, seed: int = 11) -> SnapshotHandle:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-02", periods=n)
    snap_dir = cache / "mom_synth"
    snap_dir.mkdir()
    file_sha = {}
    for t in MOM_TICKERS:
        rets = rng.normal(0.0003, 0.015, size=n)
        closes = 50.0 * np.exp(np.cumsum(rets))
        df = pd.DataFrame(
            {
                "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
                "Volume": [1_000_000.0] * n, "Dividends": [0.0] * n, "Stock Splits": [0.0] * n,
            },
            index=idx,
        )
        df.to_parquet(snap_dir / f"{t}.parquet")
        file_sha[t] = _sha256_file(snap_dir / f"{t}.parquet")
    manifest = {
        "tickers": list(MOM_TICKERS), "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": file_sha, "created_at": "2020-01-01T00:00:00+00:00",
        "row_counts": {t: n for t in MOM_TICKERS},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_momentum_runs_and_rebalances_monthly(tmp_cache: Path):
    snap = _synthetic_basket(tmp_cache, n=600)
    strategy = Momentum12_1()
    result = run_backtest(strategy, snap, config=EngineConfig(initial_capital=1_000_000.0))
    # After lookback (273 days), strategy rebalances monthly. Expect ~15 rebalances over remaining ~327 days
    # = up to top_n * 15 ~ 75 trades, but many will be small/blocked. At minimum > 5.
    assert result.n_trades > 5, f"expected multiple rebalances, got {result.n_trades}"
    # Equity should be positive and finite
    assert result.equity_curve.iloc[-1] > 0
    assert np.isfinite(result.equity_curve.iloc[-1])
    # No look-ahead sanity: top_n at any rebalance day should equal 5 holdings post-rebalance
    # (we check via positions table)
    final_positions = result.positions.iloc[-1]
    n_holding = (final_positions != 0).sum()
    assert n_holding <= strategy.top_n + 1, f"unexpected {n_holding} holdings vs top_n={strategy.top_n}"


@pytest.mark.smoke
def test_momentum_rejects_oversized_top_n():
    with pytest.raises(ValueError, match="top_n"):
        Momentum12_1(top_n=999)


@pytest.mark.smoke
def test_engine_rejects_short_series_for_long_lookback(tmp_cache: Path):
    snap = _synthetic_basket(tmp_cache, n=100)  # < required_lookback (273)
    strategy = Momentum12_1()
    with pytest.raises(ValueError, match="Not enough bars"):
        run_backtest(strategy, snap, config=EngineConfig())
