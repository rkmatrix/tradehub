"""Buy-and-hold SPY — engine calibration baseline.

The contract: emit target weight = 1.0 on the **first** trading day in the supplied
price panel, then NaN forever after. The engine respects NaN-as-hold, so this produces
exactly one trade (the initial buy) and then drifts with SPY price.

Total return through the engine should match the data-layer adjusted total return to
within ~1% (the gap is the cost of the initial trade: spread + slippage + commission).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ...data.baskets.spy_only import TICKERS as SPY_ONLY_TICKERS
from ..base import Strategy


class BuyAndHoldSPY(Strategy):
    UNIVERSE = SPY_ONLY_TICKERS
    NAME = "buy_and_hold_spy"

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame(np.nan, index=prices.index, columns=list(self.UNIVERSE))
        if len(out) > 0:
            out.iloc[0, 0] = 1.0
        return out
