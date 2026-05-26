"""P&L and performance metrics computed from the trade log.

Used at end-of-session by simulate.py and (later) by a dashboard. Keep it pure: feed
in the rows, get out the metrics.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class PerformanceSummary:
    total_trades: int
    closed_trades: int
    open_trades: int
    win_rate: float
    profit_factor: float
    total_realized_pnl: float
    avg_win: float
    avg_loss: float
    sharpe_daily: float
    max_drawdown: float


def summarize(trade_pnls: list[float], daily_equity_curve: list[float]) -> PerformanceSummary:
    """Build a one-shot summary from realized P&Ls and an equity curve."""
    arr = np.array([p for p in trade_pnls if p is not None], dtype=float)
    wins = arr[arr > 0]
    losses = arr[arr < 0]
    win_rate = float(len(wins) / len(arr)) if len(arr) > 0 else 0.0
    profit_factor = float(wins.sum() / abs(losses.sum())) if len(losses) > 0 and losses.sum() != 0 else float("inf") if len(wins) > 0 else 0.0
    avg_win = float(wins.mean()) if len(wins) > 0 else 0.0
    avg_loss = float(losses.mean()) if len(losses) > 0 else 0.0
    sharpe = 0.0
    max_dd = 0.0
    if len(daily_equity_curve) >= 2:
        eq = np.array(daily_equity_curve, dtype=float)
        rets = np.diff(eq) / eq[:-1]
        if rets.std() > 0:
            sharpe = float(rets.mean() / rets.std() * np.sqrt(252.0))
        peak = np.maximum.accumulate(eq)
        dd = (peak - eq) / peak
        max_dd = float(dd.max())
    return PerformanceSummary(
        total_trades=len(arr),
        closed_trades=len(arr),
        open_trades=0,
        win_rate=win_rate,
        profit_factor=profit_factor,
        total_realized_pnl=float(arr.sum()),
        avg_win=avg_win,
        avg_loss=avg_loss,
        sharpe_daily=sharpe,
        max_drawdown=max_dd,
    )
