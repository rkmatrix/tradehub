"""Decision layer: maps Regime → candidate strategies.

The mapping is intentionally explicit so a future addition (new regime or new strategy)
forces a code change *and* a config change rather than silently selecting nothing.
"""

from __future__ import annotations

from options_bot.regime.detector import Regime
from options_bot.strategies.base import Strategy

# Canonical regime → strategy-name mapping. The router only fires strategies that are
# both listed here AND enabled in config.yaml. We keep this dict tight on purpose:
# adding a new strategy means deciding which regime it serves.
DEFAULT_REGIME_MAP: dict[Regime, list[str]] = {
    Regime.HIGH_IV_RANGING: ["iron_condor"],
    Regime.LOW_IV_TRENDING: ["debit_vertical"],
    Regime.HIGH_IV_EVENT: ["long_straddle"],
    Regime.LOW_IV_RANGING: [],         # calendar spreads (not implemented in this phase)
    Regime.INDETERMINATE: [],
}


class StrategyRouter:
    """Picks the strategies eligible for a given regime."""

    def __init__(
        self,
        strategies: list[Strategy],
        regime_map: dict[Regime, list[str]] | None = None,
    ) -> None:
        self._by_name: dict[str, Strategy] = {s.name: s for s in strategies}
        self._regime_map = regime_map or DEFAULT_REGIME_MAP

    def candidates_for(self, regime: Regime) -> list[Strategy]:
        names = self._regime_map.get(regime, [])
        return [self._by_name[n] for n in names if n in self._by_name]

    @property
    def all_strategies(self) -> list[Strategy]:
        return list(self._by_name.values())

    def by_name(self, name: str) -> Strategy | None:
        return self._by_name.get(name)
