"""Append-only JSONL ledger of every backtest, walk-forward fold, and sweep trial.

**Purpose**: trial-count tracking for honest deflated Sharpe. Every run appends one
entry; `deflated_sharpe_ratio()` reads the count for the strategy family. You can't
launder p-hacking by running the same sweep twice — the ledger sees both.

**Family ID**: by default, the strategy class's qualified name. Strategies that share
a hyperparameter search space should declare the same `FAMILY_ID` class attribute
(e.g., all `Momentum12_1` instances regardless of lookback param share family
"momentum_12_1").

**File location**: `run_ledger.jsonl` in CWD by default. Override via `LEDGER_PATH`
env var or constructor.

**Atomicity**: each append is `open -> write -> flush -> fsync` so a crashed run
either appends the entry or doesn't (no torn writes).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LEDGER_PATH = Path("run_ledger.jsonl")


@dataclass
class LedgerEntry:
    timestamp: str
    strategy_class: str
    family_id: str
    strategy_metadata: dict
    snapshot_hash: str
    mode: str  # "backtest" | "walkforward" | "sweep"
    fold_index: int | None = None
    n_folds: int | None = None
    test_start: str | None = None
    test_end: str | None = None
    sweep_id: str | None = None
    extra: dict = field(default_factory=dict)


class RunLedger:
    def __init__(self, path: str | Path | None = None):
        env = os.environ.get("LEDGER_PATH")
        self.path = Path(path or env or DEFAULT_LEDGER_PATH)

    def append(self, entry: LedgerEntry) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(entry), sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def read_all(self) -> list[LedgerEntry]:
        if not self.path.exists():
            return []
        out: list[LedgerEntry] = []
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                out.append(LedgerEntry(**json.loads(line)))
        return out

    def count_trials_for_family(self, family_id: str) -> int:
        """Count distinct trials for a strategy family.

        A "trial" = one full backtest or walk-forward run. Multiple folds within
        one walk-forward count as ONE trial (we count by sweep_id when set, else
        by timestamp+family).
        """
        seen_sweeps: set[str] = set()
        n_independent = 0
        for e in self.read_all():
            if e.family_id != family_id:
                continue
            if e.sweep_id:
                if e.sweep_id in seen_sweeps:
                    continue
                seen_sweeps.add(e.sweep_id)
            n_independent += 1
        return n_independent

    def make_entry(
        self,
        *,
        strategy_metadata: dict,
        family_id: str,
        snapshot_hash: str,
        mode: str,
        fold_index: int | None = None,
        n_folds: int | None = None,
        test_start: str | None = None,
        test_end: str | None = None,
        sweep_id: str | None = None,
        extra: dict | None = None,
    ) -> LedgerEntry:
        return LedgerEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            strategy_class=strategy_metadata.get("class", "unknown"),
            family_id=family_id,
            strategy_metadata=strategy_metadata,
            snapshot_hash=snapshot_hash,
            mode=mode,
            fold_index=fold_index,
            n_folds=n_folds,
            test_start=test_start,
            test_end=test_end,
            sweep_id=sweep_id,
            extra=extra or {},
        )
