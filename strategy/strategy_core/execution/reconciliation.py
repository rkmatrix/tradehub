"""Reconciliation: compare two equity curves and surface divergence.

Used initially against the synthetic broker (must reconcile to ~0 bps) to prove
accounting math. In Phase 5 the second curve becomes the Alpaca paper account's
realized P&L; the divergence threshold is calibrated empirically from a 30-day SPY
paper run (the "baseline drift" — expected 10–30 bps/day from quirks like
paper-fill mid-price simulation and MOC behavior).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class ReconciliationResult:
    aligned: pd.DataFrame  # columns: ["expected", "actual", "diff_bps"]
    median_abs_bps: float
    max_abs_bps: float
    p95_abs_bps: float
    n_days: int
    breach_dates: list[pd.Timestamp]
    threshold_bps: float

    def is_passing(self) -> bool:
        return len(self.breach_dates) == 0


def reconcile(
    expected: pd.Series,
    actual: pd.Series,
    *,
    threshold_bps: float = 1.0,
) -> ReconciliationResult:
    """Diff two equity curves day-by-day.

    Args:
      expected: backtest engine's equity curve (the reference).
      actual: synthetic broker or paper broker's equity curve.
      threshold_bps: daily-return diff above this is "breach."
                     For synthetic-vs-engine, this should pass at ~0.01 bps.
                     For Alpaca paper vs engine, calibrate from SPY baseline drift.

    Returns:
      ReconciliationResult with per-day diffs in basis points of return.
    """
    common = expected.index.intersection(actual.index)
    if len(common) == 0:
        raise ValueError("expected and actual share no common dates")
    exp = expected.loc[common].astype(float)
    act = actual.loc[common].astype(float)
    # Diff daily returns, not absolute equity (so drift compounds correctly)
    exp_ret = exp.pct_change().fillna(0.0)
    act_ret = act.pct_change().fillna(0.0)
    diff_bps = (act_ret - exp_ret) * 10_000.0
    abs_diff = diff_bps.abs()
    aligned = pd.DataFrame({"expected": exp, "actual": act, "diff_bps": diff_bps})
    breach = abs_diff[abs_diff > threshold_bps].index.tolist()
    return ReconciliationResult(
        aligned=aligned,
        median_abs_bps=float(abs_diff.median()),
        max_abs_bps=float(abs_diff.max()),
        p95_abs_bps=float(np.percentile(abs_diff, 95)) if len(abs_diff) > 0 else 0.0,
        n_days=int(len(abs_diff)),
        breach_dates=breach,
        threshold_bps=threshold_bps,
    )
