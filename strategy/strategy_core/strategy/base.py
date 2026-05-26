"""Strategy ABC for the v1 backtester.

**v1 hard restriction**: universes are STATIC. The class attribute `UNIVERSE` must be
a tuple of ticker strings, validated at subclass-registration time. Dynamic universes
(e.g., "top decile by momentum from the current S&P 500") are deferred to v2 because
they require a point-in-time historical membership file we do not have on free data.

The signal contract:
  - `generate_signals(prices)` returns a DataFrame with index = trading days, columns =
    `UNIVERSE`, values = target portfolio weight as a fraction of equity.
  - **NaN means "no opinion / hold current."** The engine carries forward holdings on
    NaN dates (no rebalance). Use NaN aggressively to avoid spurious daily-drift trades.
  - Weight at row T must be computed using ONLY data with index <= T. The engine
    enforces the *execution* delay (shifts signals by one bar before trading), but
    look-ahead inside the strategy itself is the strategy author's responsibility.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

import pandas as pd


class Strategy(ABC):
    """Base class for v1 strategies. Subclasses must set class-level UNIVERSE."""

    UNIVERSE: ClassVar[tuple[str, ...]]
    NAME: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # Only validate concrete subclasses (no abstract methods remaining)
        if getattr(cls, "__abstractmethods__", None):
            return
        if not hasattr(cls, "UNIVERSE"):
            raise TypeError(f"{cls.__name__} must define class attribute UNIVERSE: tuple[str, ...]")
        u = cls.UNIVERSE
        if callable(u):
            raise TypeError(
                f"{cls.__name__}.UNIVERSE must be a static tuple[str, ...]; "
                "callables / date-dependent universes are not allowed in v1."
            )
        if not isinstance(u, tuple) or not all(isinstance(t, str) and t for t in u):
            raise TypeError(
                f"{cls.__name__}.UNIVERSE must be a non-empty tuple of ticker strings "
                f"(got {type(u).__name__}: {u!r})"
            )
        if len(u) == 0:
            raise ValueError(f"{cls.__name__}.UNIVERSE must be non-empty")
        if len(set(u)) != len(u):
            raise ValueError(f"{cls.__name__}.UNIVERSE contains duplicate tickers: {u}")

    @property
    def name(self) -> str:
        return self.NAME or type(self).__name__

    def required_lookback(self) -> int:
        """Minimum number of trading days needed before the first signal can be produced."""
        return 0

    @abstractmethod
    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        """Return target weights DataFrame.

        Args:
          prices: adjusted-close panel with index=trading days, columns=UNIVERSE tickers.

        Returns:
          DataFrame with same index and columns as `prices`. Values are target portfolio
          weights (fraction of equity). NaN means "no opinion / hold current."
        """

    def metadata(self) -> dict:
        return {
            "name": self.name,
            "class": type(self).__name__,
            "universe": list(self.UNIVERSE),
            "lookback": self.required_lookback(),
        }
