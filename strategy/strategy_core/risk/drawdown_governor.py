"""Portfolio drawdown kill switch.

Used in the live/paper runner (not the backtest, where drawdown is observed in the
report). If realized peak-to-trough drawdown exceeds `max_drawdown`, all subsequent
target weights are zeroed until a manual reset.

In v1 this is wired into the paper runner (Phase 5); the backtest reports drawdown
without halting so the full equity curve is visible.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class DrawdownGovernor:
    max_drawdown: float = 0.20  # halt at 20% peak-to-trough drawdown
    _peak: float = 0.0
    _halted: bool = False

    def update(self, equity: float) -> bool:
        """Update with the latest equity reading. Returns True if trading should halt."""
        if equity > self._peak:
            self._peak = equity
        if self._peak <= 0:
            return self._halted
        dd = (self._peak - equity) / self._peak
        if dd >= self.max_drawdown:
            self._halted = True
        return self._halted

    def reset(self) -> None:
        self._halted = False
        self._peak = 0.0

    @property
    def halted(self) -> bool:
        return self._halted


def drawdown_series(equity: pd.Series) -> pd.Series:
    peak = equity.cummax()
    return (equity - peak) / peak


def max_drawdown(equity: pd.Series) -> float:
    return float(drawdown_series(equity).min())
