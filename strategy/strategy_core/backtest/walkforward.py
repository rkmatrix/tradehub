"""Walk-forward harness.

Rolls a train/test window through the data. Each fold runs the engine on
[train_start, test_end] and extracts the test-period returns; the test returns
across all folds are concatenated into a single "stitched OOS" equity curve.

Strategy hyperparameters do not change per fold in v1 (no per-fold fitting).
This is fine for parametric reference strategies (BAH, 12-1 momentum). For
strategies with learnable parameters, swap the per-fold call to a factory that
re-fits on the train window.

OOS-guard interaction: if you pass an `OOSGuardedSnapshot`, the walk-forward
naturally only sees pre-OOS data. The OOS measurement is a separate call after
`final_evaluation()`.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd

from ..data.equity_provider import SnapshotHandle
from ..stats.run_ledger import RunLedger
from ..strategy.base import Strategy
from .engine import BacktestResult, EngineConfig, run_backtest


@dataclass
class WalkForwardConfig:
    train_years: float = 5.0
    test_years: float = 1.0
    step_years: float = 1.0
    engine_config: EngineConfig = field(default_factory=EngineConfig)


@dataclass
class FoldResult:
    fold_index: int
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    backtest: BacktestResult


@dataclass
class WalkForwardResult:
    folds: list[FoldResult]
    stitched_equity: pd.Series
    metadata: dict


def _years_to_days(y: float) -> pd.Timedelta:
    return pd.Timedelta(days=int(round(y * 365.25)))


def run_walkforward(
    strategy_factory: Callable[[], Strategy],
    snapshot: SnapshotHandle,
    *,
    config: WalkForwardConfig | None = None,
    ledger: RunLedger | None = None,
    sweep_id: str | None = None,
    start: pd.Timestamp | str | None = None,
) -> WalkForwardResult:
    """Run walk-forward backtests of `strategy_factory()` against `snapshot`.

    Parameters
    ----------
    start:
        Optional override for the earliest allowed training-window start date.
        Useful when some tickers in the snapshot only have data from a later date
        (e.g. TLT inception 1990, GLD inception 2000 in the extended snapshot).
        Defaults to the snapshot's first available date.
    """
    cfg = config or WalkForwardConfig()
    first_t, last_t = snapshot.date_range()
    if start is not None:
        first_t = max(first_t, pd.Timestamp(start))

    train_delta = _years_to_days(cfg.train_years)
    test_delta = _years_to_days(cfg.test_years)
    step_delta = _years_to_days(cfg.step_years)

    fold_idx = 0
    train_start = first_t
    fold_results: list[FoldResult] = []
    stitched_returns: list[pd.Series] = []

    while True:
        train_end = train_start + train_delta
        test_start = train_end
        test_end = min(test_start + test_delta, last_t)
        if test_start >= last_t or (test_end - test_start) < pd.Timedelta(days=30):
            break

        strategy = strategy_factory()
        result = run_backtest(
            strategy,
            snapshot,
            config=cfg.engine_config,
            start=train_start,
            end=test_end,
        )

        # Extract test-period equity curve and convert to returns
        eq = result.equity_curve
        test_eq = eq.loc[(eq.index >= test_start) & (eq.index <= test_end)]
        if len(test_eq) > 1:
            test_returns = test_eq.pct_change().dropna()
            stitched_returns.append(test_returns)

        fold_results.append(
            FoldResult(
                fold_index=fold_idx,
                train_start=train_start,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
                backtest=result,
            )
        )

        if ledger is not None:
            entry = ledger.make_entry(
                strategy_metadata=strategy.metadata(),
                family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
                snapshot_hash=snapshot.hash,
                mode="walkforward",
                fold_index=fold_idx,
                test_start=str(test_start.date()),
                test_end=str(test_end.date()),
                sweep_id=sweep_id,
            )
            ledger.append(entry)

        fold_idx += 1
        train_start = train_start + step_delta
        if train_start + train_delta + pd.Timedelta(days=30) > last_t:
            break

    if stitched_returns:
        all_rets = pd.concat(stitched_returns)
        all_rets = all_rets[~all_rets.index.duplicated(keep="first")]
        stitched_eq = (1 + all_rets).cumprod() * cfg.engine_config.initial_capital
    else:
        stitched_eq = pd.Series(dtype=float)

    return WalkForwardResult(
        folds=fold_results,
        stitched_equity=stitched_eq,
        metadata={
            "n_folds": len(fold_results),
            "snapshot_hash": snapshot.hash,
            "train_years": cfg.train_years,
            "test_years": cfg.test_years,
            "step_years": cfg.step_years,
        },
    )
