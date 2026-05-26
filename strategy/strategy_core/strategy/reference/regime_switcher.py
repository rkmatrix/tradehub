"""Regime-conditional switcher.

At each rebalance, classify the current market regime from SPY's:
  - **Trend** (bull if close > 200-DMA, else bear)
  - **Vol regime** (high if 60-day realized vol > 60th percentile of full series, else low)

Then weight three sub-strategies based on the regime:

| Regime          | Momentum | Mean rev | Low vol | Cash |
|-----------------|---------:|---------:|--------:|-----:|
| bull, low vol   |     0.5  |     0.3  |     0.2 |  0.0 |
| bull, high vol  |     0.6  |     0.2  |     0.2 |  0.0 |
| bear, low vol   |     0.0  |     0.2  |     0.5 |  0.3 |
| bear, high vol  |     0.0  |     0.0  |     0.3 |  0.7 |

Rationale:
  - Momentum dominates in bull markets (trend continuation).
  - Mean-reversion gets a small allocation everywhere except bear+high_vol
    (panic regimes break short-term reversal patterns).
  - Low-vol stocks provide some equity exposure in bear regimes without the
    full beta risk.
  - Cash dominates bear+high_vol — the regime where all our long-only strategies
    historically lose money. Better to sit out than fight the trend.

This is the strategy that — if any — should pass the regime gate. By design,
exposure goes to zero in the worst regime.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from ..base import Strategy
from .low_volatility import LowVolatility
from .mean_reversion_5d import MeanReversion5D
from .momentum_12_1 import Momentum12_1

HEDGE_TICKER = "SH"  # ProShares Short S&P 500 — 1x inverse SPY ETF, data from 2006-07
SPY_TICKER = "SPY"  # included in universe purely for regime classification; allocated 0%
SWITCHER_UNIVERSE = MOM_TICKERS + (HEDGE_TICKER, SPY_TICKER)


# Regime → {momentum, mean-rev, low-vol, hedge (SH), cash} weights.
# Hedge (SH) is a direct long position in the inverse-SPY ETF — positive return when SPY drops.
# Goal: positive Sharpe in EVERY regime, including bear regimes.
REGIME_WEIGHTS = {
    "bull_low_vol":   {"mom": 0.50, "mr": 0.30, "lv": 0.20, "hedge": 0.00},
    "bull_high_vol":  {"mom": 0.50, "mr": 0.20, "lv": 0.20, "hedge": 0.10},
    "bear_low_vol":   {"mom": 0.00, "mr": 0.10, "lv": 0.30, "hedge": 0.40},  # 20% cash
    "bear_high_vol":  {"mom": 0.00, "mr": 0.00, "lv": 0.20, "hedge": 0.60},  # 20% cash
}


class RegimeSwitcher(Strategy):
    UNIVERSE = SWITCHER_UNIVERSE
    NAME = "regime_switcher"
    FAMILY_ID = "regime_switcher"

    def __init__(
        self,
        spy_ticker: str = "SPY",
        trend_window: int = 200,
        vol_window: int = 60,
        vol_high_quantile: float = 0.60,
        rebalance_freq_days: int = 21,
    ):
        self.spy_ticker = spy_ticker
        self.trend_window = trend_window
        self.vol_window = vol_window
        self.vol_high_quantile = vol_high_quantile
        self.rebalance_freq_days = rebalance_freq_days
        # Sub-strategies
        self.mom = Momentum12_1()
        self.mr = MeanReversion5D()
        self.lv = LowVolatility()

    def required_lookback(self) -> int:
        return max(
            self.trend_window,
            self.vol_window,
            self.mom.required_lookback(),
            self.mr.required_lookback(),
            self.lv.required_lookback(),
        )

    def _classify_regime(self, spy_close: pd.Series, idx: int) -> str:
        """Point-in-time regime classification using only data <= idx.

        Vol threshold = expanding quantile of past realized vol up to idx (no look-ahead).
        Falls back to a fixed annual-vol of 0.18 when there's not enough history.
        """
        spy_now = spy_close.iloc[idx]
        spy_sma = spy_close.iloc[max(0, idx - self.trend_window + 1): idx + 1].mean()
        trend = "bull" if spy_now > spy_sma else "bear"

        spy_rets = spy_close.iloc[: idx + 1].pct_change()
        rv_series = spy_rets.rolling(self.vol_window, min_periods=max(10, self.vol_window // 2)).std() * np.sqrt(252)
        rv_now = rv_series.iloc[-1]
        past_rv = rv_series.dropna()
        if len(past_rv) >= 100:  # enough history for an empirical quantile
            threshold = float(past_rv.quantile(self.vol_high_quantile))
        else:
            threshold = 0.18  # historical SPY ~ 0.18 annual realized
        vol = "high_vol" if rv_now > threshold else "low_vol"
        return f"{trend}_{vol}"

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        signals = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        if len(prices) < self.required_lookback() + 1:
            return signals

        # Sub-strategies operate on basket-only prices (no SH column).
        basket_cols = [t for t in MOM_TICKERS if t in prices.columns]
        basket_prices = prices[basket_cols]
        mom_sig = self.mom.generate_signals(basket_prices).ffill().fillna(0.0)
        mr_sig = self.mr.generate_signals(basket_prices).ffill().fillna(0.0)
        lv_sig = self.lv.generate_signals(basket_prices).ffill().fillna(0.0)

        # Build SPY series — fall back to basket-mean proxy if SPY not in this snapshot's universe.
        if self.spy_ticker in prices.columns:
            spy_close = prices[self.spy_ticker]
        else:
            spy_close = basket_prices.mean(axis=1)

        first = self.required_lookback()
        for i in range(first, len(prices)):
            if (i - first) % self.rebalance_freq_days != 0:
                continue
            regime = self._classify_regime(spy_close, i)
            w = REGIME_WEIGHTS.get(regime, {"mom": 0.0, "mr": 0.0, "lv": 0.0, "hedge": 0.0})
            # Combine basket weights from sub-strategies
            combined_basket = (
                w["mom"] * mom_sig.iloc[i]
                + w["mr"] * mr_sig.iloc[i]
                + w["lv"] * lv_sig.iloc[i]
            )
            # Build the full signal row across full UNIVERSE (basket + SH)
            row = pd.Series(0.0, index=list(self.UNIVERSE))
            for t in combined_basket.index:
                if t in row.index:
                    row[t] = float(combined_basket[t])
            row[HEDGE_TICKER] = float(w["hedge"])
            signals.iloc[i] = row.values
        return signals

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({
            "trend_window": self.trend_window,
            "vol_window": self.vol_window,
            "vol_high_quantile": self.vol_high_quantile,
            "rebalance_freq_days": self.rebalance_freq_days,
            "uses_substrategies": ["momentum_12_1", "mean_reversion_5d", "low_volatility"],
        })
        return m
