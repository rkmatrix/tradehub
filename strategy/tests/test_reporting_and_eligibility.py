from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.backtest.walkforward import WalkForwardConfig, run_walkforward
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.reporting.eligibility import (
    EligibilityCriteria,
    EligibilityResult,
    evaluate_eligibility,
    load_eligibility_artifact,
    require_eligibility_for_live,
    write_eligibility_artifact,
)
from strategy_core.reporting.report import ReportInput, generate_report
from strategy_core.stats.run_ledger import RunLedger
from strategy_core.stats.stability import StabilityResult
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY


def _spy_snapshot(cache: Path, years: float = 8.0, seed: int = 1) -> SnapshotHandle:
    n = int(years * 252)
    rng = np.random.default_rng(seed)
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
    snap_dir = cache / "spy_test"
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
def test_report_generates_markdown_and_pngs(tmp_cache: Path, tmp_path: Path):
    snap = _spy_snapshot(tmp_cache, years=6.0)
    result = run_backtest(BuyAndHoldSPY(), snap, config=EngineConfig())
    inp = ReportInput(
        strategy_name="buy_and_hold_spy",
        family_id="BuyAndHoldSPY",
        snapshot_hash=snap.hash,
        in_sample_result=result,
    )
    out_dir = tmp_path / "rpt"
    md = generate_report(inp, out_dir)
    assert md.exists()
    assert (out_dir / "equity_in_sample.png").exists()
    assert (out_dir / "drawdown_in_sample.png").exists()
    text = md.read_text(encoding="utf-8")
    assert "buy_and_hold_spy" in text
    assert "Total return" in text


@pytest.mark.smoke
def test_eligibility_fails_when_drift_not_measured(tmp_cache: Path, tmp_path: Path):
    rng = np.random.default_rng(2)
    oos = pd.Series(rng.normal(0.001, 0.01, size=500))
    ledger = RunLedger(tmp_path / "led.jsonl")
    r = evaluate_eligibility(
        strategy_name="x",
        family_id="fam",
        oos_returns=oos,
        spy_close=None,
        stability=None,
        ledger=ledger,
    )
    assert not r.passed
    # multiple gates failed
    assert any("Stability" in s for s in r.reasons)
    assert any("Regime" in s for s in r.reasons)
    assert any("Paper drift" in s for s in r.reasons)


@pytest.mark.smoke
def test_eligibility_artifact_roundtrip(tmp_path: Path):
    rng = np.random.default_rng(3)
    oos = pd.Series(rng.normal(0.001, 0.01, size=500))
    r = evaluate_eligibility(
        strategy_name="x",
        family_id="fam",
        oos_returns=oos,
    )
    p = tmp_path / "eligibility.json"
    write_eligibility_artifact(r, p)
    r2 = load_eligibility_artifact(p)
    assert r2.artifact_hash == r.artifact_hash
    assert r2.dsr == r.dsr


@pytest.mark.smoke
def test_require_eligibility_refuses_failed_artifact(tmp_path: Path):
    rng = np.random.default_rng(4)
    oos = pd.Series(rng.normal(0.001, 0.01, size=500))
    r = evaluate_eligibility(strategy_name="x", family_id="fam", oos_returns=oos)
    assert not r.passed
    p = tmp_path / "eligibility.json"
    write_eligibility_artifact(r, p)
    with pytest.raises(PermissionError, match="eligibility FAILED"):
        require_eligibility_for_live(p)


@pytest.mark.smoke
def test_require_eligibility_refuses_missing_artifact(tmp_path: Path):
    p = tmp_path / "nothere.json"
    with pytest.raises(PermissionError, match="no eligibility artifact"):
        require_eligibility_for_live(p)
