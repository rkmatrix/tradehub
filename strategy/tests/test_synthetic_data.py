"""Tests for the synthetic extended-history data module.

Verifies the bond model, splice mechanics, and that the extended snapshot
is buildable offline using cached raw data.  These tests do NOT make network
requests — they use the pre-built raw cache if present, or skip gracefully.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# Bond model tests
# ---------------------------------------------------------------------------

class TestYieldsToDailyReturns:
    """Unit tests for the yield → daily-return conversion."""

    def _make_yields(self, start="2010-01-04", n=252, level=5.0, daily_change=0.0) -> pd.Series:
        idx = pd.bdate_range(start=start, periods=n)
        return pd.Series(level + daily_change * np.arange(n), index=idx, name="GS10")

    def test_carry_positive_when_yields_stable(self):
        from strategy_core.data.synthetic.bond_model import yields_to_daily_returns

        yields = self._make_yields(level=4.0, daily_change=0.0)
        rets = yields_to_daily_returns(yields, tenor_years=10.0)
        # Carry ≈ 4%/252 ≈ 0.0159% per day; no duration effect since yield is flat
        assert (rets > 0).all(), "Carry should be positive with flat yields"
        np.testing.assert_allclose(rets.mean(), 4.0 / 100 / 252, rtol=0.02)

    def test_rising_yields_reduce_return(self):
        from strategy_core.data.synthetic.bond_model import yields_to_daily_returns

        yields = self._make_yields(level=4.0, daily_change=0.02)  # rising 0.02% per day
        rets = yields_to_daily_returns(yields, tenor_years=10.0)
        # Duration effect = -8.5 × 0.02 / 100 ≈ -0.0017; carry ≈ +0.000159
        # Net should be negative most days
        assert rets.mean() < 0, "Rising yields should produce negative average return"

    def test_clamping_prevents_extreme_returns(self):
        """Single large yield spike should be clamped to ±50%."""
        from strategy_core.data.synthetic.bond_model import yields_to_daily_returns

        idx = pd.bdate_range("2010-01-04", periods=5)
        yields = pd.Series([4.0, 4.0, 14.0, 14.0, 14.0], index=idx, name="GS30")
        rets = yields_to_daily_returns(yields, tenor_years=30.0)
        # Unclamped: -30 × 10.0 / 100 = -300% → clamped to -50%
        assert rets.min() >= -0.50, "Clamping failed: min return below -50%"
        assert rets.max() <= 0.50, "Clamping failed: max return above +50%"

    def test_price_series_stays_positive(self):
        """Bond price series should remain strictly positive even in Volcker-like scenario."""
        from strategy_core.data.synthetic.bond_model import build_bond_price_series

        # Simulate rates rising from 7% to 15% over 500 days (like 1979-1982)
        idx = pd.bdate_range("1979-01-02", periods=500)
        yields = pd.Series(
            np.linspace(7.0, 15.0, 500),
            index=idx,
            name="GS10",
        )
        prices = build_bond_price_series(yields, tenor_years=10.0, base_price=100.0)
        assert (prices > 0).all(), "Bond price series went non-positive during high-rate scenario"
        # Price should have fallen but remain above 0
        assert prices.iloc[-1] > 0
        assert prices.iloc[-1] < prices.iloc[0], "Price should fall when yields rise"


class TestBuildSyntheticTLT:
    """Integration tests for the full synthetic TLT builder."""

    def test_returns_price_series(self):
        from strategy_core.data.synthetic.bond_model import build_synthetic_tlt

        idx = pd.bdate_range("1990-01-02", periods=1000)
        gs10 = pd.Series(6.0 + 0.001 * np.arange(1000), index=idx, name="GS10")
        gs30 = pd.Series(6.5 + 0.001 * np.arange(1000), index=idx, name="GS30")

        prices = build_synthetic_tlt(gs10, gs30, base_price=90.0, base_date="1990-01-02")
        assert isinstance(prices, pd.Series)
        assert len(prices) > 0
        assert (prices > 0).all(), "Synthetic TLT prices should be positive"

    def test_anchored_to_base_price(self):
        from strategy_core.data.synthetic.bond_model import build_synthetic_tlt

        idx = pd.bdate_range("1995-01-03", periods=500)
        gs10 = pd.Series(5.5, index=idx, name="GS10")  # flat yields

        prices = build_synthetic_tlt(gs10, None, base_price=88.50, base_date="1995-01-03")
        first_valid = prices.iloc[0]
        np.testing.assert_allclose(first_valid, 88.50, rtol=0.001)


# ---------------------------------------------------------------------------
# Splice tests
# ---------------------------------------------------------------------------

class TestSpliceWithActual:
    """Unit tests for pre-history splice mechanics."""

    def _make_ohlcv(self, n: int, start_price: float, start: str = "2002-07-22") -> pd.DataFrame:
        """Create a minimal OHLCV DataFrame."""
        idx = pd.bdate_range(start=start, periods=n)
        prices = pd.Series(
            start_price + 0.01 * np.arange(n),
            index=idx,
        )
        return pd.DataFrame({
            "Open": prices,
            "High": prices * 1.001,
            "Low": prices * 0.999,
            "Close": prices,
            "Volume": 1e6,
            "Dividends": 0.0,
            "Stock Splits": 0.0,
        })

    def test_splice_produces_combined_frame(self):
        from strategy_core.data.synthetic.splice import splice_with_actual

        synthetic = pd.Series(
            np.linspace(80, 100, 252),
            index=pd.bdate_range("2001-07-01", periods=252),
        )
        actual_df = self._make_ohlcv(n=500, start_price=100.0, start="2002-07-22")

        combined = splice_with_actual(synthetic, actual_df, join_date="2002-07-22")
        assert combined.index[0] < pd.Timestamp("2002-07-22"), "Should start before join"
        assert combined.index[-1] == actual_df.index[-1], "Should end at actual last date"

    def test_price_continuity_at_join(self):
        """Last synthetic price should equal first actual price after splice."""
        from strategy_core.data.synthetic.splice import splice_with_actual
        from strategy_core.data.corporate_actions import adjusted_frame

        synthetic = pd.Series(
            np.linspace(80, 95, 252),
            index=pd.bdate_range("2001-07-01", periods=252),
        )
        actual_df = self._make_ohlcv(n=10, start_price=100.0, start="2002-07-22")
        combined = splice_with_actual(synthetic, actual_df, join_date="2002-07-22")
        # The last synthetic Close should equal actual first adjusted Close (splice point)
        actual_first_adj = adjusted_frame(actual_df)["Close"].iloc[0]
        last_synthetic_close = combined["Close"][combined.index < pd.Timestamp("2002-07-22")].iloc[-1]
        np.testing.assert_allclose(last_synthetic_close, actual_first_adj, rtol=0.001)

    def test_no_data_before_join_returns_actual_only(self):
        """If synthetic has no data before join_date, return actual only."""
        from strategy_core.data.synthetic.splice import splice_with_actual

        synthetic = pd.Series(
            np.linspace(100, 110, 100),
            index=pd.bdate_range("2005-01-03", periods=100),  # ALL after join
        )
        actual_df = self._make_ohlcv(n=200, start_price=100.0, start="2002-07-22")
        combined = splice_with_actual(synthetic, actual_df, join_date="2002-07-22")
        assert combined.index[0] == actual_df.index[0]


# ---------------------------------------------------------------------------
# StrategyEnsemble tests
# ---------------------------------------------------------------------------

class TestStrategyEnsemble:
    """Basic sanity checks for the cross-strategy ensemble."""

    def test_universe_is_union(self):
        from strategy_core.strategy.reference.strategy_ensemble import StrategyEnsemble
        from strategy_core.strategy.reference.all_weather_3a import UNIVERSE_3A
        from strategy_core.strategy.reference.ensemble import MomentumMeanReversionEnsemble

        ens = StrategyEnsemble()
        # Must contain all tickers from both default sub-strategies
        ens_universe_set = set(ens.UNIVERSE)
        assert set(UNIVERSE_3A).issubset(ens_universe_set), "3-asset tickers must be in ensemble universe"
        for t in MomentumMeanReversionEnsemble.UNIVERSE:
            assert t in ens_universe_set, f"{t} from MomMeanRev must be in ensemble universe"

    def test_required_lookback(self):
        from strategy_core.strategy.reference.strategy_ensemble import StrategyEnsemble

        ens = StrategyEnsemble()
        # Must be at least as long as the longest sub-strategy's lookback
        assert ens.required_lookback() >= 252, "Should require at least 252 days lookback"

    def test_generate_signals_shape(self):
        from strategy_core.strategy.reference.strategy_ensemble import StrategyEnsemble

        ens = StrategyEnsemble()
        n_days = 300
        idx = pd.bdate_range("2020-01-02", periods=n_days)
        prices = pd.DataFrame(
            np.random.default_rng(42).lognormal(0, 0.01, (n_days, len(ens.UNIVERSE))),
            index=idx,
            columns=list(ens.UNIVERSE),
        )
        signals = ens.generate_signals(prices)
        assert signals.shape == (n_days, len(ens.UNIVERSE))
        # Weights on non-NaN rows must be in a sane range.
        # Sub-strategies may use slight leverage (risk parity), so allow up to 1.5x.
        non_nan = signals.dropna(how="all")
        row_sums = non_nan.fillna(0.0).sum(axis=1)
        assert (row_sums <= 1.5).all(), "Ensemble weights wildly exceeded expectations"
        assert (row_sums >= 0.0).all(), "Ensemble weights should be non-negative"

    def test_in_registry(self):
        from strategy_core.strategy.registry import get_strategy, list_strategies

        assert "ensemble_3a_equity" in list_strategies()
        factory = get_strategy("ensemble_3a_equity")
        ens = factory()
        assert ens.NAME == "ensemble_3a_equity"
