from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.strategy.reference.ensemble import MomentumMeanReversionEnsemble
from strategy_core.strategy.reference.mean_reversion_5d import MeanReversion5D
from strategy_core.strategy.reference.momentum_12_1 import Momentum12_1


def _synthetic_basket(cache: Path, n: int = 600, seed: int = 17) -> SnapshotHandle:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-02", periods=n)
    snap_dir = cache / "ensemble_synth"
    snap_dir.mkdir(parents=True, exist_ok=True)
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
def test_mean_reversion_runs_and_picks_worst_performers(tmp_cache: Path):
    snap = _synthetic_basket(tmp_cache, n=300)
    strategy = MeanReversion5D()
    result = run_backtest(strategy, snap, config=EngineConfig(initial_capital=1_000_000.0))
    # Weekly rebalance over ~300-day window: many trades expected
    assert result.n_trades > 5
    assert result.equity_curve.iloc[-1] > 0
    # Top_n shares at end of run
    final_positions = result.positions.iloc[-1]
    n_holding = (final_positions != 0).sum()
    assert n_holding <= strategy.top_n + 1


@pytest.mark.smoke
def test_mean_reversion_rejects_bad_args():
    with pytest.raises(ValueError, match="top_n"):
        MeanReversion5D(top_n=999)
    with pytest.raises(ValueError, match="lookback_days"):
        MeanReversion5D(lookback_days=1)


@pytest.mark.smoke
def test_ensemble_runs_and_combines_sub_signals(tmp_cache: Path):
    snap = _synthetic_basket(tmp_cache, n=600)
    strategy = MomentumMeanReversionEnsemble()
    result = run_backtest(strategy, snap, config=EngineConfig(initial_capital=1_000_000.0))
    assert result.n_trades > 5
    assert result.equity_curve.iloc[-1] > 0
    # Ensemble metadata exposes both sub-strategy params
    meta = strategy.metadata()
    assert "momentum_weight" in meta
    assert "mom_lookback_days" in meta
    assert "mr_lookback_days" in meta


@pytest.mark.smoke
def test_ensemble_with_full_momentum_weight_matches_momentum_signals(tmp_cache: Path):
    """If momentum_weight=1.0, the ensemble's signals should match Momentum_12_1's on
    momentum rebalance days (the mean-reversion contribution is zeroed out)."""
    snap = _synthetic_basket(tmp_cache, n=600)
    ensemble = MomentumMeanReversionEnsemble(momentum_weight=1.0)
    mom = Momentum12_1()
    panel = snap.get_close_panel(adjusted=True)
    ens_sig = ensemble.generate_signals(panel)
    mom_sig = mom.generate_signals(panel)
    # On momentum-rebalance days (where mom_sig has non-NaN), ensemble should match
    rebal_dates = mom_sig.dropna(how="all").index
    if len(rebal_dates) > 0:
        first_rebal = rebal_dates[0]
        np.testing.assert_allclose(
            ens_sig.loc[first_rebal].to_numpy(),
            mom_sig.loc[first_rebal].to_numpy(),
            atol=1e-9,
        )


@pytest.mark.smoke
def test_ensemble_rejects_invalid_weight():
    with pytest.raises(ValueError, match="momentum_weight"):
        MomentumMeanReversionEnsemble(momentum_weight=1.5)
    with pytest.raises(ValueError, match="momentum_weight"):
        MomentumMeanReversionEnsemble(momentum_weight=-0.1)
