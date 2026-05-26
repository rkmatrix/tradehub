"""Overfit gotcha — must-fail reference strategy.

This strategy demonstrates classic data-dredging: it scans the first `train_window`
trading days of input to find the single calendar-day-of-month (1..31) whose average
return is highest, then goes long only on that day for the remainder of the series.

With 31 candidate days and limited training data, the "best" day is overwhelmingly
likely to be noise. The strategy will show:
  - Positive in-sample Sharpe (mechanically — we picked the best day)
  - Near-zero out-of-sample Sharpe
  - Negative *deflated* Sharpe (Phase 4 rigor stack must flag it)

If the Phase 4 stats stack does NOT flag this strategy as overfit, the stack is
broken. This is the canary.

Ships in Phase 2 so the failing test is red while we build the stats stack — not
added at the end as a victory lap.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.spy_only import TICKERS as SPY_ONLY_TICKERS
from ..base import Strategy


class OverfitGotcha(Strategy):
    UNIVERSE = SPY_ONLY_TICKERS
    NAME = "overfit_gotcha_day_of_month"

    def __init__(self, train_window: int = 504):
        # 504 trading days ≈ 2 years; enough to find a "best day" by noise
        self.train_window = train_window
        self._chosen_day: int | None = None

    def required_lookback(self) -> int:
        return self.train_window

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        if len(prices) <= self.train_window:
            return pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))

        # Pick the best day-of-month from the training window
        train = prices.iloc[: self.train_window]
        train_ret = train[self.UNIVERSE[0]].pct_change().dropna()
        by_dom = train_ret.groupby(train_ret.index.day).mean()
        self._chosen_day = int(by_dom.idxmax())

        # Out-of-sample portion: target weight = 1.0 only on the chosen day-of-month, else NaN
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        oos = prices.iloc[self.train_window:]
        mask = oos.index.day == self._chosen_day
        signals.iloc[self.train_window:, 0] = np.where(mask, 1.0, 0.0)
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({"train_window": self.train_window, "chosen_day": self._chosen_day})
        return m
