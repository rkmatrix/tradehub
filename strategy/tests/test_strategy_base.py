"""Tests for Strategy ABC validation."""
from __future__ import annotations

import pandas as pd
import pytest

from strategy_core.strategy.base import Strategy


@pytest.mark.smoke
def test_valid_subclass_registers():
    class Good(Strategy):
        UNIVERSE = ("AAPL", "MSFT")

        def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
            return prices * 0

    Good()  # constructible


@pytest.mark.smoke
def test_missing_universe_raises():
    with pytest.raises(TypeError, match="UNIVERSE"):
        class _Bad(Strategy):
            def generate_signals(self, prices):
                return prices


@pytest.mark.smoke
def test_callable_universe_rejected():
    with pytest.raises(TypeError, match="static tuple"):
        class _Bad(Strategy):
            UNIVERSE = lambda self: ("AAPL",)  # noqa: E731

            def generate_signals(self, prices):
                return prices


@pytest.mark.smoke
def test_list_universe_rejected():
    with pytest.raises(TypeError, match="tuple of ticker strings"):
        class _Bad(Strategy):
            UNIVERSE = ["AAPL", "MSFT"]  # type: ignore[assignment]

            def generate_signals(self, prices):
                return prices


@pytest.mark.smoke
def test_duplicate_tickers_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        class _Bad(Strategy):
            UNIVERSE = ("AAPL", "AAPL")

            def generate_signals(self, prices):
                return prices


@pytest.mark.smoke
def test_empty_universe_rejected():
    with pytest.raises((TypeError, ValueError)):
        class _Bad(Strategy):
            UNIVERSE: tuple[str, ...] = ()

            def generate_signals(self, prices):
                return prices
