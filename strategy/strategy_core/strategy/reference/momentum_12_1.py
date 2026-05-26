"""Cross-sectional 12-1 momentum on the fixed momentum basket.

On each rebalance date: compute (price[T-skip] / price[T-skip-lookback] - 1) for
each ticker, rank, the top-N get equal weight 1/N, rest 0. Hold until next rebalance.

**Expected Sharpe on this universe**: ~0.1-0.3 net of costs is reasonable. The
literature 0.4-0.7 numbers are pre-2010, gross, on much larger cross-sections; on
a 25-name basket post-2015 with full transaction costs and the cross-sectional
factor partially arbitraged out, 0.3+ would be impressive. >1.0 = bug hunt, not
celebration.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from ..base import Strategy


class Momentum12_1(Strategy):
    UNIVERSE = MOM_TICKERS
    NAME = "momentum_12_1"
    FAMILY_ID = "momentum_12_1"

    def __init__(
        self,
        lookback_days: int = 252,
        skip_days: int = 21,
        top_n: int = 5,
        rebalance_freq_days: int = 21,
    ):
        if top_n > len(self.UNIVERSE):
            raise ValueError(f"top_n={top_n} > universe size {len(self.UNIVERSE)}")
        self.lookback_days = lookback_days
        self.skip_days = skip_days
        self.top_n = top_n
        self.rebalance_freq_days = rebalance_freq_days

    def required_lookback(self) -> int:
        return self.lookback_days + self.skip_days

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        if len(prices) < self.required_lookback() + 1:
            return signals

        first_signal_idx = self.required_lookback()
        weight = 1.0 / self.top_n
        ticker_to_pos = {t: i for i, t in enumerate(self.UNIVERSE)}

        for i in range(first_signal_idx, len(prices)):
            if (i - first_signal_idx) % self.rebalance_freq_days != 0:
                continue
            t_skip = i - self.skip_days
            t_lookback = t_skip - self.lookback_days
            if t_lookback < 0:
                continue
            mom = prices.iloc[t_skip] / prices.iloc[t_lookback] - 1.0
            valid = mom.dropna()
            if len(valid) < self.top_n:
                continue
            top = valid.nlargest(self.top_n).index
            signals.iloc[i] = 0.0
            for t in top:
                signals.iat[i, ticker_to_pos[t]] = weight
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update(
            {
                "lookback_days": self.lookback_days,
                "skip_days": self.skip_days,
                "top_n": self.top_n,
                "rebalance_freq_days": self.rebalance_freq_days,
            }
        )
        return m
