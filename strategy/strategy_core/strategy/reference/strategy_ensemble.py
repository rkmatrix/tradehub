"""Cross-strategy capital ensemble: diversification *between* strategies.

Allocates fixed fractions of capital across N independent sub-strategies, each
operating on its own universe.  The combined signal is the sum of each
sub-strategy's target-weight signal scaled by its allocation fraction.

Default ensemble (the v3.3 candidate):
  - 1/3 → risk_parity_3a_voltarget  (SPY + TLT + GLD, cross-asset)
  - 1/3 → ensemble_mom_meanrev       (momentum + mean-reversion basket)
  - 1/3 → low_volatility             (low-beta defensive basket)

Design rationale
----------------
The three strategies have low pairwise return correlation:
  * Risk parity = cross-asset diversification (equity, rates, gold)
  * Momentum    = exploits trend continuation in equities
  * Low-vol     = exploits the low-beta anomaly; anti-correlated with momentum
    during crowded unwinds

By blending these, the ensemble targets:
  (a) Lower max-drawdown than any single strategy
  (b) Better bear+high-vol regime coverage (risk parity and low-vol both survive)
  (c) Higher Sharpe than a 100%-equity momentum strategy

Universe
--------
The combined universe is the union of all sub-strategy universes.  The engine
receives the combined price panel; each sub-strategy only uses its own columns.

Signal generation
-----------------
On each rebalance day, the ensemble emits the weighted sum of sub-strategy signals.
NaN = hold is respected: if a sub-strategy is not rebalancing, its previously-held
weights (forward-filled) are used rather than emitting NaN for its contribution.
The ensemble itself emits a new combined target on any day *any* sub-strategy
rebalances (at least one sub-strategy is at a rebalance boundary).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..base import Strategy
from .all_weather_3a import UNIVERSE_3A
from .ensemble import MomentumMeanReversionEnsemble
from .low_volatility import LowVolatility
from .risk_parity_voltarget import RiskParity3AVolTarget

# Default combined universe: union of all default sub-strategy universes (sorted, deduped)
_DEFAULT_UNIVERSE: tuple[str, ...] = tuple(sorted(
    set(UNIVERSE_3A)
    | set(MomentumMeanReversionEnsemble.UNIVERSE)
    | set(LowVolatility.UNIVERSE)
))


def _build_default_sub_strategies() -> list[tuple[Strategy, float]]:
    """Return the default three sub-strategies with equal 1/3 weights."""
    return [
        (RiskParity3AVolTarget(), 1.0 / 3),
        (MomentumMeanReversionEnsemble(), 1.0 / 3),
        (LowVolatility(), 1.0 / 3),
    ]


def _build_conservative_sub_strategies() -> list[tuple[Strategy, float]]:
    """50% risk parity + 25% momentum-meanrev + 25% low-vol.

    Increases the defensive cross-asset component so the ensemble maintains
    positive Sharpe in bear+high-vol regimes where pure momentum strategies
    tend to crash.
    """
    return [
        (RiskParity3AVolTarget(), 0.50),
        (MomentumMeanReversionEnsemble(), 0.25),
        (LowVolatility(), 0.25),
    ]


class StrategyEnsemble(Strategy):
    """Blend N independent sub-strategies by capital allocation weight.

    Parameters
    ----------
    sub_strategies:
        List of (strategy_instance, allocation_weight) tuples.  Weights should
        sum to 1.0 but this is not enforced — the engine normalises if needed.
    rebalance_on_any:
        If True (default), emit a new combined signal on any day any sub-strategy
        emits a signal.  If False, only rebalance on days ALL sub-strategies emit.
    """

    NAME = "ensemble_3a_equity"
    FAMILY_ID = "ensemble_3a_equity"
    # Class-level UNIVERSE = the default combined universe.  At runtime, each
    # instance sets self.UNIVERSE (instance attribute) to the union of its actual
    # sub-strategy universes, which may differ from this default.
    UNIVERSE: tuple[str, ...] = _DEFAULT_UNIVERSE

    def __init__(
        self,
        sub_strategies: list[tuple[Strategy, float]] | None = None,
        *,
        rebalance_on_any: bool = True,
    ):
        self._sub = sub_strategies or _build_default_sub_strategies()
        self.rebalance_on_any = rebalance_on_any
        # Union of all sub-strategy universes (deterministic order: sorted)
        all_tickers: set[str] = set()
        for strat, _ in self._sub:
            all_tickers.update(strat.UNIVERSE)
        # Set as instance attribute so strategy_instance.UNIVERSE returns this
        self.UNIVERSE = tuple(sorted(all_tickers))

    def required_lookback(self) -> int:
        return max(s.required_lookback() for s, _ in self._sub)

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        universe = self.UNIVERSE
        out = pd.DataFrame(np.nan, index=prices.index, columns=list(universe))

        # Run each sub-strategy and forward-fill its signals
        sub_signals: list[tuple[pd.DataFrame, pd.DataFrame, float]] = []
        for strat, weight in self._sub:
            # Give each sub-strategy only the columns it knows about
            sub_cols = [c for c in strat.UNIVERSE if c in prices.columns]
            if not sub_cols:
                continue
            sub_prices = prices[sub_cols]
            raw_sig = strat.generate_signals(sub_prices)
            # Forward-fill so we always have the current target weight, not just on rebalance days
            filled = raw_sig.reindex(columns=list(universe)).ffill().fillna(0.0)
            sub_signals.append((raw_sig, filled, weight))

        if not sub_signals:
            return out

        # Determine rebalance days
        for i in range(len(prices)):
            if self.rebalance_on_any:
                # Rebalance if any sub-strategy emitted a non-NaN signal today
                any_rebal = any(
                    bool(raw_sig.iloc[i].notna().any())
                    for raw_sig, _, _ in sub_signals
                )
            else:
                # Rebalance only when ALL sub-strategies emit
                any_rebal = all(
                    bool(raw_sig.iloc[i].notna().any())
                    for raw_sig, _, _ in sub_signals
                )

            if any_rebal:
                # Blend: weighted sum of each sub-strategy's current (filled) targets
                combined = pd.Series(0.0, index=list(universe))
                for _, filled, weight in sub_signals:
                    combined += weight * filled.iloc[i]
                out.iloc[i] = combined.values

        return out

    def metadata(self) -> dict:
        m = super().metadata()
        sub_meta = []
        for strat, weight in self._sub:
            sub_meta.append({
                "strategy": strat.name,
                "family_id": getattr(strat, "FAMILY_ID", type(strat).__name__),
                "allocation_weight": weight,
                "universe": list(strat.UNIVERSE),
            })
        m.update({
            "sub_strategies": sub_meta,
            "rebalance_on_any": self.rebalance_on_any,
        })
        return m


class StrategyEnsembleConservative(StrategyEnsemble):
    """50% risk_parity_3a_voltarget + 25% ensemble_mom_meanrev + 25% low_volatility.

    Increases the defensive cross-asset weight so the ensemble has positive
    expected Sharpe in bear+high-vol regimes.  Equal-weight (1/3 each) causes
    the momentum component to dominate during bear markets; 50/25/25 gives the
    risk-parity component enough weight to offset momentum drawdowns.
    """

    NAME = "ensemble_3a_conservative"
    FAMILY_ID = "ensemble_3a_conservative"
    UNIVERSE: tuple[str, ...] = _DEFAULT_UNIVERSE

    def __init__(self, *, rebalance_on_any: bool = True):
        super().__init__(
            sub_strategies=_build_conservative_sub_strategies(),
            rebalance_on_any=rebalance_on_any,
        )
