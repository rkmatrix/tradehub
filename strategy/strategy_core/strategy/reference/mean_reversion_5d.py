"""Short-term mean reversion on the fixed basket.

On each rebalance date (weekly by default): compute the trailing 5-day return for
each ticker, **long the worst N** (most oversold), equal-weighted. Hold one week.

Theory: short-term price reversal (DeBondt & Thaler 1985, Jegadeesh 1990). Buyers
overreact to bad news on a 1-week timescale; mean reversion delivers a small edge.

**Expected on this 25-name large-cap basket post-2014**: modest Sharpe (0.0–0.4 net
of costs). The anomaly has been arbitraged in liquid US large-caps for years. The
strategy's value is REGIME COMPLEMENTARITY with 12-1 momentum: mean reversion tends
to do better in choppy / bear-rally regimes where momentum fails.

> 1.0 Sharpe = bug hunt, not celebration.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from ..base import Strategy


class MeanReversion5D(Strategy):
    UNIVERSE = MOM_TICKERS
    NAME = "mean_reversion_5d"
    FAMILY_ID = "mean_reversion_5d"

    def __init__(
        self,
        lookback_days: int = 5,
        top_n: int = 5,
        rebalance_freq_days: int = 5,
    ):
        if top_n > len(self.UNIVERSE):
            raise ValueError(f"top_n={top_n} > universe size {len(self.UNIVERSE)}")
        if lookback_days < 2:
            raise ValueError(f"lookback_days={lookback_days} must be >= 2")
        self.lookback_days = lookback_days
        self.top_n = top_n
        self.rebalance_freq_days = rebalance_freq_days

    def required_lookback(self) -> int:
        return self.lookback_days + 1

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        if len(prices) < self.required_lookback() + 1:
            return signals

        first = self.required_lookback()
        weight = 1.0 / self.top_n
        ticker_to_pos = {t: i for i, t in enumerate(self.UNIVERSE)}

        for i in range(first, len(prices)):
            if (i - first) % self.rebalance_freq_days != 0:
                continue
            t_start = i - self.lookback_days
            ret = prices.iloc[i] / prices.iloc[t_start] - 1.0
            valid = ret.dropna()
            if len(valid) < self.top_n:
                continue
            # Long the WORST performers (expecting reversal)
            bottom = valid.nsmallest(self.top_n).index
            signals.iloc[i] = 0.0
            for t in bottom:
                signals.iat[i, ticker_to_pos[t]] = weight
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({
            "lookback_days": self.lookback_days,
            "top_n": self.top_n,
            "rebalance_freq_days": self.rebalance_freq_days,
        })
        return m
