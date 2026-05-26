from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.oos_guard import (
    OOSAccessError,
    final_evaluation,
    oos_holdout,
)
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file


def _fake_snapshot(cache: Path, n: int = 60) -> SnapshotHandle:
    idx = pd.bdate_range("2024-01-02", periods=n)
    df = pd.DataFrame(
        {
            "Open": np.linspace(100, 110, n),
            "High": np.linspace(101, 111, n),
            "Low": np.linspace(99, 109, n),
            "Close": np.linspace(100, 110, n),
            "Volume": [1_000_000.0] * n,
            "Dividends": [0.0] * n,
            "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = cache / "oos_synth"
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
def test_guarded_get_bars_truncates_at_oos_start(tmp_cache: Path):
    snap = _fake_snapshot(tmp_cache, n=60)
    full = snap.get_bars("SPY", adjusted=False)
    oos_start = full.index[40]
    with oos_holdout(snap, oos_start) as guarded:
        bars = guarded.get_bars("SPY", adjusted=False)
        assert bars.index.max() < oos_start
        assert len(bars) == 40
        # date_range narrows too
        first, last = guarded.date_range()
        assert last < oos_start


@pytest.mark.smoke
def test_peek_oos_without_token_raises(tmp_cache: Path):
    snap = _fake_snapshot(tmp_cache, n=60)
    oos_start = snap.get_bars("SPY", adjusted=False).index[40]
    with oos_holdout(snap, oos_start) as guarded:
        with pytest.raises(OOSAccessError, match="OOS access denied"):
            guarded.peek_oos("SPY")


@pytest.mark.smoke
def test_peek_oos_with_token_succeeds(tmp_cache: Path):
    snap = _fake_snapshot(tmp_cache, n=60)
    oos_start = snap.get_bars("SPY", adjusted=False).index[40]
    with oos_holdout(snap, oos_start) as guarded:
        inner, token = final_evaluation(guarded)
        assert inner is snap
        oos_bars = guarded.peek_oos("SPY", token=token, adjusted=False)
        assert oos_bars.index.min() >= oos_start
        assert len(oos_bars) == 20


@pytest.mark.smoke
def test_engine_runs_against_guarded_snapshot(tmp_cache: Path):
    """The engine should consume an OOSGuardedSnapshot transparently and see only pre-OOS data."""
    from strategy_core.backtest.engine import run_backtest
    from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY

    snap = _fake_snapshot(tmp_cache, n=60)
    oos_start = snap.get_bars("SPY", adjusted=False).index[40]
    with oos_holdout(snap, oos_start) as guarded:
        result = run_backtest(BuyAndHoldSPY(), guarded)
    assert result.equity_curve.index.max() < oos_start
    assert len(result.equity_curve) == 40
