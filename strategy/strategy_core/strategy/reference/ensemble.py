"""Ensemble: 50/50 weighted combination of 12-1 momentum and 5-day mean reversion.

Both sub-strategies trade the same fixed basket but on different timescales:
  - Momentum_12_1 looks at trailing 12-month returns, rebalances monthly.
  - MeanReversion_5D looks at trailing 5-day returns, rebalances weekly.

Combination rule:
  - Hold weight for each sub-strategy is forward-filled from its last rebalance.
  - On any day that EITHER sub-strategy rebalances, emit a new combined target:
        combined_w[t] = momentum_weight * mom_w[t] + (1 - momentum_weight) * mr_w[t]
  - On other days, emit NaN (engine holds).

Why it might pass where the parts don't:
  - 12-1 momentum tends to be regime-concentrated (works in bull/high-vol).
  - Short-term reversal tends to work in choppy/sideways regimes.
  - Combined exposure can cover more regimes — possibly passing the lower-95-CI > 0
    in ≥3 of 4 regimes that singletons fail.

Hyperparameters:
  - momentum_weight: fraction allocated to momentum (default 0.5). The remainder
    goes to mean reversion.
  - Sub-strategy params inherit defaults.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.momentum_basket_v1 import TICKERS as MOM_TICKERS
from ..base import Strategy
from .mean_reversion_5d import MeanReversion5D
from .momentum_12_1 import Momentum12_1


class MomentumMeanReversionEnsemble(Strategy):
    UNIVERSE = MOM_TICKERS
    NAME = "ensemble_mom_meanrev"
    FAMILY_ID = "ensemble_mom_meanrev"

    def __init__(
        self,
        momentum_weight: float = 0.5,
        mom_lookback_days: int = 252,
        mom_skip_days: int = 21,
        mom_top_n: int = 5,
        mom_rebalance_days: int = 21,
        mr_lookback_days: int = 5,
        mr_top_n: int = 5,
        mr_rebalance_days: int = 5,
    ):
        if not 0.0 <= momentum_weight <= 1.0:
            raise ValueError(f"momentum_weight={momentum_weight} must be in [0,1]")
        self.momentum_weight = momentum_weight
        self.mom = Momentum12_1(
            lookback_days=mom_lookback_days,
            skip_days=mom_skip_days,
            top_n=mom_top_n,
            rebalance_freq_days=mom_rebalance_days,
        )
        self.mr = MeanReversion5D(
            lookback_days=mr_lookback_days,
            top_n=mr_top_n,
            rebalance_freq_days=mr_rebalance_days,
        )

    def required_lookback(self) -> int:
        return max(self.mom.required_lookback(), self.mr.required_lookback())

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        mom_sig = self.mom.generate_signals(prices)
        mr_sig = self.mr.generate_signals(prices)
        # Last-known weights per sub-strategy on each day
        mom_filled = mom_sig.ffill().fillna(0.0)
        mr_filled = mr_sig.ffill().fillna(0.0)
        combined = self.momentum_weight * mom_filled + (1.0 - self.momentum_weight) * mr_filled
        # Emit new ensemble target on any day either sub-strategy rebalanced
        rebal_mask = mom_sig.notna().any(axis=1) | mr_sig.notna().any(axis=1)
        out = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        for i, is_rebal in enumerate(rebal_mask):
            if bool(is_rebal):
                out.iloc[i] = combined.iloc[i]
        return out

    def metadata(self) -> dict:
        m = super().metadata()
        m.update({
            "momentum_weight": self.momentum_weight,
            "mom_lookback_days": self.mom.lookback_days,
            "mom_top_n": self.mom.top_n,
            "mom_rebalance_days": self.mom.rebalance_freq_days,
            "mr_lookback_days": self.mr.lookback_days,
            "mr_top_n": self.mr.top_n,
            "mr_rebalance_days": self.mr.rebalance_freq_days,
        })
        return m
