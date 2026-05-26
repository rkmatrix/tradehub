"""Three-asset all-weather strategy: SPY + TLT + GLD.

The simplest realistic path to passing the regime gate. Equity (SPY) for growth,
long bonds (TLT) for deflationary / rate-cut periods, gold (GLD) for inflation /
crisis hedges. These three asset classes have low pairwise correlation; in
particular TLT and GLD tend to rally during bear+high_vol equity regimes
(flight-to-safety), which is the regime that long-only equity strategies fail.

Two variants:
  - `AllWeather3A`           — equal-weight 33/33/33, monthly rebalance.
  - `RiskParity3A`           — weight inversely to trailing 60-day realized vol,
                                so the lowest-vol asset gets the highest weight.
                                Classic Bridgewater All Weather construction.

These are deliberately simple. The point is to demonstrate that cross-asset
diversification (not strategy complexity) is what unlocks the regime gate.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..base import Strategy

UNIVERSE_3A: tuple[str, ...] = ("SPY", "TLT", "GLD")


class AllWeather3A(Strategy):
    UNIVERSE = UNIVERSE_3A
    NAME = "all_weather_3a"
    FAMILY_ID = "all_weather_3a"

    def __init__(self, rebalance_freq_days: int = 21):
        self.rebalance_freq_days = rebalance_freq_days

    def required_lookback(self) -> int:
        return 1

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        weight = 1.0 / len(self.UNIVERSE)
        for i in range(0, len(prices)):
            if i % self.rebalance_freq_days != 0:
                continue
            row = pd.Series(0.0, index=list(self.UNIVERSE))
            valid_count = 0
            for t in self.UNIVERSE:
                if t in prices.columns and pd.notna(prices.iloc[i].get(t, float("nan"))):
                    valid_count += 1
            if valid_count == 0:
                continue
            w = 1.0 / valid_count
            for t in self.UNIVERSE:
                if t in prices.columns and pd.notna(prices.iloc[i].get(t, float("nan"))):
                    row[t] = w
            signals.iloc[i] = row.values
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({"rebalance_freq_days": self.rebalance_freq_days})
        return m


class RiskParity3A(Strategy):
    UNIVERSE = UNIVERSE_3A
    NAME = "risk_parity_3a"
    FAMILY_ID = "risk_parity_3a"

    def __init__(self, vol_window: int = 60, rebalance_freq_days: int = 21):
        self.vol_window = vol_window
        self.rebalance_freq_days = rebalance_freq_days

    def required_lookback(self) -> int:
        return self.vol_window + 1

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        log_rets = np.log(prices / prices.shift(1))
        rv = log_rets.rolling(self.vol_window, min_periods=max(20, self.vol_window // 2)).std()

        first = self.required_lookback()
        for i in range(first, len(prices)):
            if (i - first) % self.rebalance_freq_days != 0:
                continue
            vols = rv.iloc[i]
            valid = vols.dropna()
            valid = valid[valid > 1e-6]  # avoid div-by-zero
            if len(valid) < 2:
                continue
            # Inverse-vol weights normalized to sum to 1
            inv_vol = 1.0 / valid
            weights = inv_vol / inv_vol.sum()
            row = pd.Series(0.0, index=list(self.UNIVERSE))
            for t, w in weights.items():
                row[t] = float(w)
            signals.iloc[i] = row.values
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({"vol_window": self.vol_window, "rebalance_freq_days": self.rebalance_freq_days})
        return m
