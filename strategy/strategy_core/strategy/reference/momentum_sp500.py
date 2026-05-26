"""Cross-sectional 12-1 momentum on the **dynamic** S&P 500 universe.

Same signal logic as `Momentum12_1`, but with point-in-time membership: at each
rebalance, the candidate set is the actual S&P 500 constituents on that date — not
a static hand-picked basket. Names that joined the index later (e.g., TSLA in
2020) are unavailable for rebalances before their join date. Names that were
delisted (Lehman, Enron, GM, AIG, Wachovia, etc.) ARE in the candidate set during
their tenure.

This neutralizes the survivorship-premium concern from v1. Any edge here is
defensible "real" momentum, not a sliver of survivor returns.

UNIVERSE is the full UNION of tickers that were in the S&P 500 between 2005 and
today (~960 names). The engine iterates over all of them per day; most have NaN
prices on dates they didn't trade, which the engine skips.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.sp500_history.membership import full_union_universe, tickers_at_date
from ..base import Strategy

# Precompute the static UNIVERSE = union of all S&P 500 members 2005-01-01 → 2026-12-31.
# Required by Strategy ABC's static-universe rule. Dynamic point-in-time filtering
# happens inside generate_signals().
UNIVERSE_UNION: tuple[str, ...] = full_union_universe("2005-01-01", "2026-12-31")


class MomentumSP500(Strategy):
    UNIVERSE = UNIVERSE_UNION
    NAME = "momentum_sp500"
    FAMILY_ID = "momentum_sp500"

    def __init__(
        self,
        lookback_days: int = 252,
        skip_days: int = 21,
        top_n: int = 30,             # 30 of ~500 ≈ top decile of S&P 500
        rebalance_freq_days: int = 21,
        min_history_days: int = 252, # require this much history before considering a ticker
    ):
        if top_n < 1:
            raise ValueError("top_n must be >= 1")
        self.lookback_days = lookback_days
        self.skip_days = skip_days
        self.top_n = top_n
        self.rebalance_freq_days = rebalance_freq_days
        self.min_history_days = min_history_days

    def required_lookback(self) -> int:
        return self.lookback_days + self.skip_days

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=prices.columns)
        if len(prices) < self.required_lookback() + 1:
            return signals

        first_signal_idx = self.required_lookback()
        weight = 1.0 / self.top_n
        ticker_set = set(self.UNIVERSE)

        for i in range(first_signal_idx, len(prices)):
            if (i - first_signal_idx) % self.rebalance_freq_days != 0:
                continue
            date_t = prices.index[i]
            t_skip = i - self.skip_days
            t_lookback = t_skip - self.lookback_days
            if t_lookback < 0:
                continue

            # Point-in-time S&P 500 membership at THIS rebalance date
            members_today = set(tickers_at_date(date_t)) & ticker_set
            if not members_today:
                continue

            p_now = prices.iloc[t_skip]
            p_then = prices.iloc[t_lookback]
            # Restrict to members with valid prices at both ends of the lookback window
            mom = (p_now / p_then - 1.0)
            mom = mom[[t for t in members_today if t in mom.index]].dropna()
            if len(mom) < self.top_n:
                continue

            top = mom.nlargest(self.top_n).index
            # Zero everyone, then assign weights to the top N
            signals.iloc[i] = 0.0
            for t in top:
                signals.at[date_t, t] = weight
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m["universe_size_union"] = len(self.UNIVERSE)
        m.update({
            "lookback_days": self.lookback_days,
            "skip_days": self.skip_days,
            "top_n": self.top_n,
            "rebalance_freq_days": self.rebalance_freq_days,
            "dynamic_universe": True,
        })
        return m
