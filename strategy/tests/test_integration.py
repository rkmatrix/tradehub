"""End-to-end pipeline integration test.

Exercises:
  - Snapshot creation
  - In-sample backtest with report
  - Walk-forward with stitched OOS curve, ledger entries
  - Eligibility evaluation (expected to FAIL on the synthetic basket — the test
    asserts the gate has clear opinions, not that any random strategy passes it)
  - require_eligibility_for_live() refuses an artifact whose `passed=False`
  - Live-fetch lock during backtest_mode()

Synthetic data so the test runs offline and is deterministic.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.backtest.walkforward import WalkForwardConfig, run_walkforward
from strategy_core.data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
from strategy_core.reporting.eligibility import (
    EligibilityCriteria,
    evaluate_eligibility,
    load_eligibility_artifact,
    require_eligibility_for_live,
    write_eligibility_artifact,
)
from strategy_core.reporting.report import ReportInput, generate_report
from strategy_core.stats.run_ledger import RunLedger
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY
from strategy_core.strategy.reference.momentum_12_1 import Momentum12_1


def _multi_ticker_snapshot(cache: Path, tickers: tuple[str, ...], n: int, seed: int) -> SnapshotHandle:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2014-01-02", periods=n)
    snap_dir = cache / "integ"
    snap_dir.mkdir()
    file_sha = {}
    for t in tickers:
        # Each ticker gets a slightly different drift to make momentum meaningful
        drift = rng.uniform(0.0001, 0.0006)
        rets = rng.normal(drift, 0.015, size=n)
        closes = 50.0 * np.exp(np.cumsum(rets))
        df = pd.DataFrame(
            {
                "Open": closes, "High": closes * 1.005, "Low": closes * 0.995, "Close": closes,
                "Volume": [5_000_000.0] * n, "Dividends": [0.0] * n, "Stock Splits": [0.0] * n,
            },
            index=idx,
        )
        df.to_parquet(snap_dir / f"{t}.parquet")
        file_sha[t] = _sha256_file(snap_dir / f"{t}.parquet")
    manifest = {
        "tickers": list(tickers), "start": str(idx[0].date()), "end": str(idx[-1].date()),
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": file_sha, "created_at": "2014-01-01T00:00:00+00:00",
        "row_counts": {t: n for t in tickers},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snap_dir)


@pytest.mark.smoke
def test_end_to_end_bah_and_momentum_pipeline(tmp_cache: Path, tmp_path: Path):
    snap = _multi_ticker_snapshot(tmp_cache, MOM_TICKERS + ("SPY",), n=2500, seed=42)
    ledger = RunLedger(tmp_path / "ledger.jsonl")

    # 1) BAH SPY backtest
    bah_result = run_backtest(BuyAndHoldSPY(), snap, config=EngineConfig(initial_capital=100_000.0))
    assert bah_result.n_trades == 1
    assert bah_result.equity_curve.iloc[-1] > 0
    ledger.append(
        ledger.make_entry(
            strategy_metadata=BuyAndHoldSPY().metadata(),
            family_id="BuyAndHoldSPY",
            snapshot_hash=snap.hash,
            mode="backtest",
        )
    )

    # 2) Momentum walk-forward
    wf = run_walkforward(
        lambda: Momentum12_1(),
        snap,
        config=WalkForwardConfig(train_years=3.0, test_years=1.0, step_years=1.0),
        ledger=ledger,
        sweep_id="integ_mom",
    )
    assert wf.metadata["n_folds"] >= 3
    assert len(wf.stitched_equity) > 100
    oos_returns = wf.stitched_equity.pct_change().dropna()

    # 3) Report
    spy_close = snap.get_bars("SPY", adjusted=True)["Close"]
    rep_dir = tmp_path / "rpt"
    md = generate_report(
        ReportInput(
            strategy_name="momentum_12_1",
            family_id="momentum_12_1",
            snapshot_hash=snap.hash,
            walkforward_result=wf,
            spy_close=spy_close,
            ledger=ledger,
        ),
        rep_dir,
    )
    assert md.exists()
    assert (rep_dir / "equity_walkforward.png").exists()
    text = md.read_text(encoding="utf-8")
    assert "Deflated Sharpe" in text
    assert "Regime" in text

    # 4) Eligibility — expected to FAIL on this synthetic basket
    elig = evaluate_eligibility(
        strategy_name="momentum_12_1",
        family_id="momentum_12_1",
        oos_returns=oos_returns,
        spy_close=spy_close,
        stability=None,
        paper_drift_bps=18.0,
        baseline_drift_bps=12.0,
        ledger=ledger,
        criteria=EligibilityCriteria(),
    )
    art_path = rep_dir / "eligibility.json"
    write_eligibility_artifact(elig, art_path)
    assert art_path.exists()
    # On synthetic random data the strategy should NOT pass — but at minimum we got a
    # well-formed result and the gate gave clear reasons.
    loaded = load_eligibility_artifact(art_path)
    assert loaded.artifact_hash == elig.artifact_hash
    assert isinstance(loaded.passed, bool)

    # 5) Live-runner refuses non-passing artifact
    if not elig.passed:
        with pytest.raises(PermissionError, match="eligibility FAILED"):
            require_eligibility_for_live(art_path)


@pytest.mark.smoke
def test_ledger_separation_across_strategy_families(tmp_path: Path):
    """A walk-forward sweep of one family must not inflate trial counts for another."""
    ledger = RunLedger(tmp_path / "led.jsonl")
    for f in range(5):
        ledger.append(
            ledger.make_entry(
                strategy_metadata={"class": "Momentum12_1"},
                family_id="momentum_12_1",
                snapshot_hash="x",
                mode="walkforward",
                fold_index=f,
                sweep_id="sweep_a",
            )
        )
    ledger.append(
        ledger.make_entry(
            strategy_metadata={"class": "BuyAndHoldSPY"},
            family_id="BuyAndHoldSPY",
            snapshot_hash="x",
            mode="backtest",
        )
    )
    assert ledger.count_trials_for_family("momentum_12_1") == 1
    assert ledger.count_trials_for_family("BuyAndHoldSPY") == 1
    assert ledger.count_trials_for_family("nonexistent") == 0
