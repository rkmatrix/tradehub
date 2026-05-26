"""Strategy registry — maps names to factory callables for the CLI."""
from __future__ import annotations

from collections.abc import Callable

from .base import Strategy
from .reference.buy_and_hold import BuyAndHoldSPY
from .reference.ensemble import MomentumMeanReversionEnsemble
from .reference.all_weather_3a import AllWeather3A, RiskParity3A
from .reference.risk_parity_voltarget import RiskParity3AVolTarget
from .reference.low_volatility import LowVolatility
from .reference.mean_reversion_5d import MeanReversion5D
from .reference.momentum_12_1 import Momentum12_1
from .reference.momentum_sp500 import MomentumSP500
from .reference.overfit_gotcha import OverfitGotcha
from .reference.regime_switcher import RegimeSwitcher
from .reference.strategy_ensemble import StrategyEnsemble, StrategyEnsembleConservative

_REGISTRY: dict[str, Callable[[], Strategy]] = {
    BuyAndHoldSPY.NAME: BuyAndHoldSPY,
    Momentum12_1.NAME: Momentum12_1,
    MeanReversion5D.NAME: MeanReversion5D,
    LowVolatility.NAME: LowVolatility,
    MomentumMeanReversionEnsemble.NAME: MomentumMeanReversionEnsemble,
    MomentumSP500.NAME: MomentumSP500,
    RegimeSwitcher.NAME: RegimeSwitcher,
    AllWeather3A.NAME: AllWeather3A,
    RiskParity3A.NAME: RiskParity3A,
    RiskParity3AVolTarget.NAME: RiskParity3AVolTarget,
    OverfitGotcha.NAME: OverfitGotcha,
    StrategyEnsemble.NAME: StrategyEnsemble,
    StrategyEnsembleConservative.NAME: StrategyEnsembleConservative,
}


def get_strategy(name: str) -> Callable[[], Strategy]:
    if name not in _REGISTRY:
        raise KeyError(f"Strategy {name!r} not in registry. Available: {sorted(_REGISTRY)}")
    return _REGISTRY[name]


def list_strategies() -> list[str]:
    return sorted(_REGISTRY.keys())


def get_strategy(name: str) -> Callable[[], Strategy]:
    if name not in _REGISTRY:
        raise KeyError(f"Strategy {name!r} not in registry. Available: {sorted(_REGISTRY)}")
    return _REGISTRY[name]


def list_strategies() -> list[str]:
    return sorted(_REGISTRY.keys())
