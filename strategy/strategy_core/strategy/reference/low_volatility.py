"""Low-volatility defensive strategy.

At each rebalance: rank the basket by trailing 60-day realized volatility, long
the bottom decile (lowest-vol names) equal-weighted. Hold one month.

**Why this might pass the regime gate**: empirically, low-vol stocks have lower
drawdowns in bear markets than high-vol/high-beta names. They give up some upside
in bull markets in exchange for downside protection. A low-vol strategy is the
natural complement to momentum (which goes long the recent winners — often the
highest-beta names that fall hardest in panics).

**Reference**: Frazzini & Pedersen (2014) "Betting Against Beta," AQR.

Uses the same fixed 25-name basket as `Momentum12_1` for direct comparability.
Even though this basket is small, it has names with meaningfully different vol
profiles (utilities/staples vs. tech/financials).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from ..base import Strategy


class LowVolatility(Strategy):
    UNIVERSE = MOM_TICKERS
    NAME = "low_volatility"
    FAMILY_ID = "low_volatility"

    def __init__(
        self,
        vol_window: int = 60,
        top_n: int = 5,
        rebalance_freq_days: int = 21,
    ):
        if top_n > len(self.UNIVERSE):
            raise ValueError(f"top_n={top_n} > universe size {len(self.UNIVERSE)}")
        if vol_window < 5:
            raise ValueError(f"vol_window={vol_window} too small")
        self.vol_window = vol_window
        self.top_n = top_n
        self.rebalance_freq_days = rebalance_freq_days

    def required_lookback(self) -> int:
        return self.vol_window + 1

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        if len(prices) < self.required_lookback() + 1:
            return signals

        # Compute trailing realized vol per ticker (rolling std of log returns)
        log_rets = np.log(prices / prices.shift(1))
        realized_vol = log_rets.rolling(self.vol_window, min_periods=max(20, self.vol_window // 2)).std()

        first = self.required_lookback()
        weight = 1.0 / self.top_n
        ticker_to_pos = {t: i for i, t in enumerate(self.UNIVERSE)}

        for i in range(first, len(prices)):
            if (i - first) % self.rebalance_freq_days != 0:
                continue
            vols = realized_vol.iloc[i]
            valid = vols.dropna()
            if len(valid) < self.top_n:
                continue
            # Long the LOWEST-vol names
            bottom = valid.nsmallest(self.top_n).index
            signals.iloc[i] = 0.0
            for t in bottom:
                signals.iat[i, ticker_to_pos[t]] = weight
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({
            "vol_window": self.vol_window,
            "top_n": self.top_n,
            "rebalance_freq_days": self.rebalance_freq_days,
        })
        return m
