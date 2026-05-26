"""Phase 4 canary: the overfit gotcha must be flagged by the rigor stack.

If this test passes when the gotcha looks "real" (raw Sharpe positive) but the
DSR / deflated_value catches it (DSR < threshold, deflated_value < 0), then the
stats stack is working as designed.

If this test ever starts failing on the gotcha side (i.e., the stack says the
gotcha is "real"), the stack is broken — find the regression before trusting
DSR on any other strategy.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.stats.sharpe import deflated_sharpe_ratio, sharpe_ratio
from strategy_core.strategy.reference.overfit_gotcha import OverfitGotcha


def _random_synth_snapshot(cache: Path, n: int, seed: int) -> SnapshotHandle:
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0003, 0.011, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2020-01-02", periods=n)
    df = pd.DataFrame(
        {
            "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
            "Volume": [5_000_000.0] * n, "Dividends": [0.0] * n, "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = cache / f"gotcha_{seed}"
    snap_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2020-01-01T00:00:00+00:00", "row_counts": {"SPY": n},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_gotcha_dsr_below_pass_threshold(tmp_cache: Path):
    """Across multiple seeds, gotcha must NEVER pass DSR ≥ 0.95 on random data.

    We pick a moderate train_window so the gotcha has limited data to find a "best
    day" — typical of real-world over-fitting on small samples. With 31 candidate
    days searched internally, the deflation should always render DSR < 0.95.
    """
    failures = []
    for seed in (11, 22, 33, 44, 55):
        snap = _random_synth_snapshot(tmp_cache / f"set1_{seed}", n=800, seed=seed)
        strategy = OverfitGotcha(train_window=252)
        result = run_backtest(strategy, snap, config=EngineConfig(initial_capital=100_000.0))

        # Test-period returns: after train_window
        eq = result.equity_curve
        if len(eq) <= strategy.train_window + 10:
            continue
        oos_eq = eq.iloc[strategy.train_window:]
        oos_rets = oos_eq.pct_change().dropna()
        raw_sr = sharpe_ratio(oos_rets)
        # The gotcha searches 31 days internally
        result_dsr = deflated_sharpe_ratio(oos_rets, n_trials=31)
        if result_dsr["dsr"] >= 0.95:
            failures.append((seed, raw_sr, result_dsr))
    assert not failures, (
        "Stats stack broken: gotcha passed DSR ≥ 0.95 on random data for seeds "
        + str([(f[0], f[1], f[2]['dsr']) for f in failures])
    )


@pytest.mark.smoke
def test_gotcha_deflated_value_typically_negative(tmp_cache: Path):
    """At least 3 of 5 seeds should produce a negative `deflated_value` for the gotcha."""
    n_negative = 0
    for seed in (11, 22, 33, 44, 55):
        snap = _random_synth_snapshot(tmp_cache / f"set2_{seed}", n=800, seed=seed)
        strategy = OverfitGotcha(train_window=252)
        result = run_backtest(strategy, snap, config=EngineConfig(initial_capital=100_000.0))
        eq = result.equity_curve
        if len(eq) <= strategy.train_window + 10:
            continue
        oos_rets = eq.iloc[strategy.train_window:].pct_change().dropna()
        r = deflated_sharpe_ratio(oos_rets, n_trials=31)
        if r["deflated_value"] < 0:
            n_negative += 1
    assert n_negative >= 3, f"only {n_negative}/5 seeds had negative deflated_value"
