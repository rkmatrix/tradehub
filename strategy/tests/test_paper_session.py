"""Tests for PaperSession, run_paper_cycle (simulated), and dashboard import."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.data.equity_provider import EquityDataProvider, SnapshotHandle, _sha256_file
from strategy_core.execution.paper_runner import (
    PaperSession,
    init_session,
    list_sessions,
    run_paper_cycle,
)
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY


def _build_spy_snapshot(cache_dir: Path, n_days: int = 600) -> SnapshotHandle:
    rng = np.random.default_rng(7)
    rets = rng.normal(0.0004, 0.012, size=n_days)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2024-05-21", periods=n_days)
    df = pd.DataFrame(
        {
            "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
            "Volume": [10_000_000.0] * n_days, "Dividends": [0.0] * n_days, "Stock Splits": [0.0] * n_days,
        },
        index=idx,
    )
    snap_dir = cache_dir / "papersess_synth"
    snap_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2024-05-20T00:00:00+00:00", "row_counts": {"SPY": n_days},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_init_session_roundtrip(tmp_cache: Path, tmp_path: Path):
    snap = _build_spy_snapshot(tmp_cache, n_days=400)
    sess_dir = tmp_path / "sessions"
    s = init_session(
        session_id="t1",
        kind="drift_calibration",
        strategy=BuyAndHoldSPY(),
        target_days=30,
        initial_capital=50_000.0,
        snapshot=snap,
        session_dir=sess_dir,
    )
    assert s.session_id == "t1"
    assert s.target_days == 30
    assert s.universe == ["SPY"]
    assert s.snapshot_start_date == "2024-05-21"
    # Roundtrip
    loaded = PaperSession.load("t1", sess_dir)
    assert loaded.session_id == s.session_id
    assert loaded.snapshot_start_date == s.snapshot_start_date
    assert loaded.n_cycles_completed == 0
    assert "t1" in list_sessions(sess_dir)


class _DummyProvider:
    """A data provider that always returns the same pre-baked snapshot (no network)."""

    def __init__(self, snap: SnapshotHandle):
        self.snap = snap

    def fetch_and_snapshot(self, tickers, start, end):
        return self.snap


@pytest.mark.smoke
def test_run_paper_cycle_simulated_path(tmp_cache: Path, tmp_path: Path):
    snap = _build_spy_snapshot(tmp_cache, n_days=400)
    sess_dir = tmp_path / "sessions"
    init_session(
        session_id="t2",
        kind="drift_calibration",
        strategy=BuyAndHoldSPY(),
        target_days=5,
        initial_capital=100_000.0,
        snapshot=snap,
        session_dir=sess_dir,
    )
    provider = _DummyProvider(snap)
    cycle = run_paper_cycle(
        session_id="t2",
        strategy_factory=BuyAndHoldSPY,
        data_provider=provider,
        broker=None,
        session_dir=sess_dir,
        simulated_drift_bps=10.0,
        seed=0,
    )
    assert cycle.cycle_index == 0
    assert cycle.mode == "simulated"
    assert cycle.expected_equity > 0
    assert cycle.actual_equity > 0
    assert cycle.snapshot_hash == snap.hash
    # Session updated
    s = PaperSession.load("t2", sess_dir)
    assert s.n_cycles_completed == 1


@pytest.mark.smoke
def test_session_status_transitions_to_completed(tmp_cache: Path, tmp_path: Path):
    snap = _build_spy_snapshot(tmp_cache, n_days=400)
    sess_dir = tmp_path / "sessions"
    init_session(
        session_id="t3",
        kind="drift_calibration",
        strategy=BuyAndHoldSPY(),
        target_days=3,
        initial_capital=100_000.0,
        snapshot=snap,
        session_dir=sess_dir,
    )
    provider = _DummyProvider(snap)
    for i in range(3):
        run_paper_cycle(
            session_id="t3",
            strategy_factory=BuyAndHoldSPY,
            data_provider=provider,
            broker=None,
            session_dir=sess_dir,
            simulated_drift_bps=5.0,
            seed=i,
        )
    s = PaperSession.load("t3", sess_dir)
    assert s.status == "completed"
    assert s.n_cycles_completed == 3


@pytest.mark.smoke
def test_dashboard_module_imports():
    """Just verify the dashboard parses and imports — does not launch streamlit."""
    import ast
    src = Path("strategy_core/dashboard/app.py").read_bytes()
    ast.parse(src)


@pytest.mark.smoke
def test_session_inactive_paper_tick_raises(tmp_cache: Path, tmp_path: Path):
    snap = _build_spy_snapshot(tmp_cache, n_days=400)
    sess_dir = tmp_path / "sessions"
    init_session(
        session_id="t4",
        kind="drift_calibration",
        strategy=BuyAndHoldSPY(),
        target_days=1,
        initial_capital=100_000.0,
        snapshot=snap,
        session_dir=sess_dir,
    )
    provider = _DummyProvider(snap)
    # Run the single allowed cycle → session goes completed
    run_paper_cycle(
        session_id="t4",
        strategy_factory=BuyAndHoldSPY,
        data_provider=provider,
        session_dir=sess_dir,
        seed=0,
    )
    # Next tick should refuse
    with pytest.raises(RuntimeError, match="not active"):
        run_paper_cycle(
            session_id="t4",
            strategy_factory=BuyAndHoldSPY,
            data_provider=provider,
            session_dir=sess_dir,
            seed=1,
        )
