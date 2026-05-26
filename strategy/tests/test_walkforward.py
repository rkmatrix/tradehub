from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.walkforward import WalkForwardConfig, run_walkforward
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.stats.run_ledger import RunLedger
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY


def _long_synth(cache: Path, years: float = 8.0) -> SnapshotHandle:
    n = int(years * 252)
    rng = np.random.default_rng(1)
    rets = rng.normal(0.0004, 0.012, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2016-01-04", periods=n)
    df = pd.DataFrame(
        {
            "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
            "Volume": [10_000_000.0] * n, "Dividends": [0.0] * n, "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = cache / "wf_synth"
    snap_dir.mkdir()
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2016-01-01T00:00:00+00:00", "row_counts": {"SPY": n},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_walkforward_runs_bah_and_stitches(tmp_cache: Path, tmp_path: Path):
    snap = _long_synth(tmp_cache, years=7.0)
    ledger = RunLedger(tmp_path / "ledger.jsonl")
    cfg = WalkForwardConfig(train_years=2.0, test_years=1.0, step_years=1.0)
    result = run_walkforward(
        lambda: BuyAndHoldSPY(),
        snap,
        config=cfg,
        ledger=ledger,
        sweep_id="test_sweep_bah",
    )
    assert result.metadata["n_folds"] >= 3
    assert len(result.stitched_equity) > 200
    # Ledger has one entry per fold
    entries = ledger.read_all()
    assert len(entries) == result.metadata["n_folds"]
    assert all(e.family_id == "BuyAndHoldSPY" for e in entries)
    # Sweep dedup: counts as ONE trial despite N folds
    assert ledger.count_trials_for_family("BuyAndHoldSPY") == 1
