"""Volatility-targeting overlay.

Wraps any base Strategy and post-processes its signals so that the **synthetic
portfolio vol** (computed from the base strategy's weights and asset returns)
tracks a target. This is the most-common production technique for taming
drawdowns without sacrificing long-run Sharpe.

Mechanics per rebalance:
  1. Get base strategy's target weights `w_base[t]`.
  2. Compute synthetic portfolio returns over the last `vol_window` days:
        port_ret[s] = (w_base.shift(1) * asset_returns).sum(axis=1)
  3. Realized vol = std(port_ret[-vol_window:]) * sqrt(252).
  4. Scale = clip(target_vol / realized_vol, scale_min, scale_max).
  5. Optional drawdown brake: if synthetic equity drawdown exceeds
        `dd_brake_threshold`, multiply scale by (1 - dd_brake_severity).
  6. Emit `w_base * scale` as the wrapper's target weights.

Concrete subclasses pick a base and target_vol — see `risk_parity_3a_voltarget`.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..base import Strategy


class VolTargetMixin:
    """Mixin providing volatility-targeting logic. Concrete subclass must:
      - Inherit (VolTargetMixin, Strategy) and define UNIVERSE
      - Set `self._base = <BaseStrategy()>` in `__init__`
      - Optionally override the class variables below.

    A mixin (not Strategy subclass) avoids triggering Strategy's UNIVERSE check
    on the abstract wrapper itself.
    """

    target_vol: float = 0.10        # annualized portfolio vol target
    vol_window: int = 60            # rolling window for realized vol
    scale_min: float = 0.30         # never scale below this (avoid crazy de-risking)
    scale_max: float = 1.50         # cap leverage (no >1.5x gross)
    dd_brake_threshold: float = 0.15  # synthetic DD beyond this triggers extra scaling
    dd_brake_severity: float = 0.50   # by how much (50% reduction at threshold + linear)

    def required_lookback(self) -> int:
        return max(self._base.required_lookback(), self.vol_window + 1)

    def _compute_scale_series(self, base_weights: pd.DataFrame, returns: pd.DataFrame) -> pd.Series:
        """Per-date scale factor in [scale_min, scale_max]."""
        # Synthetic returns under base weights (lag by 1 to avoid look-ahead)
        port_ret = (base_weights.shift(1).fillna(0.0) * returns).sum(axis=1)
        realized_vol = port_ret.rolling(self.vol_window, min_periods=max(20, self.vol_window // 2)).std() * np.sqrt(252)
        # Default scaler
        scaler = (self.target_vol / realized_vol).clip(lower=self.scale_min, upper=self.scale_max)
        scaler = scaler.fillna(1.0)

        # Synthetic equity drawdown brake
        synth_equity = (1 + port_ret).cumprod()
        peak = synth_equity.cummax()
        dd = (synth_equity - peak) / peak
        # Brake fraction: 0 at no DD, scales linearly to dd_brake_severity at threshold,
        # capped at dd_brake_severity beyond.
        excess = (-dd - self.dd_brake_threshold).clip(lower=0)  # how far past threshold
        brake = (1.0 - self.dd_brake_severity * np.minimum(excess / max(self.dd_brake_threshold, 1e-6), 1.0))
        scaler = scaler * brake
        return scaler.clip(lower=self.scale_min, upper=self.scale_max)

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        base_signals = self._base.generate_signals(prices)
        # Forward-fill base weights so vol estimate is on a continuously-held portfolio
        held = base_signals.ffill().fillna(0.0)
        returns = prices.pct_change().fillna(0.0)
        scale = self._compute_scale_series(held, returns)
        # Apply scale ONLY on dates the base strategy emitted a signal (preserve NaN-as-hold)
        out = pd.DataFrame(np.nan, index=base_signals.index, columns=base_signals.columns)
        rebal_dates = base_signals.dropna(how="all").index
        for d in rebal_dates:
            s = scale.loc[d] if d in scale.index else 1.0
            out.loc[d] = base_signals.loc[d] * float(s)
        return out

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({
            "wrapper": "vol_target",
            "target_vol": self.target_vol,
            "vol_window": self.vol_window,
            "scale_min": self.scale_min,
            "scale_max": self.scale_max,
            "dd_brake_threshold": self.dd_brake_threshold,
            "dd_brake_severity": self.dd_brake_severity,
            "base_strategy": type(self._base).__name__,
        })
        return m
