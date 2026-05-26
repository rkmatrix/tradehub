from __future__ import annotations

from pathlib import Path

import pytest

from strategy_core.stats.run_ledger import RunLedger


@pytest.mark.smoke
def test_append_and_read_roundtrip(tmp_path: Path):
    ledger = RunLedger(tmp_path / "ledger.jsonl")
    e1 = ledger.make_entry(
        strategy_metadata={"class": "Foo", "lookback": 10},
        family_id="foo",
        snapshot_hash="abc123",
        mode="backtest",
    )
    e2 = ledger.make_entry(
        strategy_metadata={"class": "Foo", "lookback": 20},
        family_id="foo",
        snapshot_hash="abc123",
        mode="backtest",
    )
    ledger.append(e1)
    ledger.append(e2)
    entries = ledger.read_all()
    assert len(entries) == 2
    assert entries[0].family_id == "foo"


@pytest.mark.smoke
def test_count_trials_counts_independent_runs(tmp_path: Path):
    ledger = RunLedger(tmp_path / "ledger.jsonl")
    for lb in (10, 20, 30, 40, 50):
        ledger.append(
            ledger.make_entry(
                strategy_metadata={"class": "Foo", "lookback": lb},
                family_id="foo",
                snapshot_hash="x",
                mode="backtest",
            )
        )
    assert ledger.count_trials_for_family("foo") == 5
    assert ledger.count_trials_for_family("bar") == 0


@pytest.mark.smoke
def test_sweep_groups_count_as_one_trial(tmp_path: Path):
    ledger = RunLedger(tmp_path / "ledger.jsonl")
    # 3 walk-forward folds under one sweep
    for fold in range(3):
        ledger.append(
            ledger.make_entry(
                strategy_metadata={"class": "Foo"},
                family_id="foo",
                snapshot_hash="x",
                mode="walkforward",
                fold_index=fold,
                sweep_id="sweep_abc",
            )
        )
    # Plus one standalone backtest
    ledger.append(
        ledger.make_entry(
            strategy_metadata={"class": "Foo"},
            family_id="foo",
            snapshot_hash="x",
            mode="backtest",
        )
    )
    # Expect 2 trials (one sweep, one backtest), not 4
    assert ledger.count_trials_for_family("foo") == 2
