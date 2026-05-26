"""Test the dynamic-universe MomentumSP500 strategy using a synthetic snapshot.

We don't need real yfinance data — just verify the strategy:
  - Respects point-in-time membership (doesn't trade tickers before they joined)
  - Picks top-N by 12-1 momentum from the active members
  - Survives missing-data tickers (NaN prices for delisted dates)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from strategy_core.data.sp500_history.membership import tickers_at_date
from strategy_core.strategy.reference.momentum_sp500 import (
    UNIVERSE_UNION,
    MomentumSP500,
)


@pytest.mark.smoke
def test_universe_union_static_and_large():
    # Static tuple, large universe
    assert isinstance(UNIVERSE_UNION, tuple)
    assert len(UNIVERSE_UNION) > 800  # Should be ~960 for 2005-2026
    assert all(isinstance(t, str) for t in UNIVERSE_UNION)


@pytest.mark.smoke
def test_strategy_rejects_bad_top_n():
    with pytest.raises(ValueError, match="top_n"):
        MomentumSP500(top_n=0)


@pytest.mark.smoke
def test_signals_only_for_pit_members():
    """Build a synthetic price panel covering the full union. Verify that on a
    historical rebalance day, the strategy only emits weights for tickers that
    were actually S&P 500 members on that day."""
    strategy = MomentumSP500(lookback_days=20, skip_days=5, top_n=5, rebalance_freq_days=20)

    # Build ~300-day panel from 2019 (when ABNB, COIN didn't exist yet)
    rng = np.random.default_rng(42)
    n = 300
    idx = pd.bdate_range("2019-01-02", periods=n)
    # Random walks for 50 representative tickers; rest NaN
    sample = list(UNIVERSE_UNION[:50])
    prices = pd.DataFrame(index=idx, columns=list(UNIVERSE_UNION), dtype=float)
    for t in sample:
        rets = rng.normal(0.0005, 0.02, size=n)
        prices[t] = 100.0 * np.exp(np.cumsum(rets))

    signals = strategy.generate_signals(prices)
    # Find a signal date
    nonzero_days = signals.dropna(how="all")
    assert not nonzero_days.empty, "strategy emitted no signals"

    # Pick a rebalance date and check that all selected tickers were members on that day
    first_rebal = nonzero_days.index[0]
    selected = signals.loc[first_rebal].dropna()
    selected_nonzero = selected[selected > 0].index.tolist()
    members_on_date = set(tickers_at_date(first_rebal))
    bad = [t for t in selected_nonzero if t not in members_on_date]
    assert not bad, f"strategy selected non-members on {first_rebal}: {bad}"


@pytest.mark.smoke
def test_handles_all_nan_prices_gracefully():
    """If all prices are NaN, strategy should produce no signals — not raise."""
    strategy = MomentumSP500()
    n = 400
    idx = pd.bdate_range("2020-01-02", periods=n)
    prices = pd.DataFrame(np.nan, index=idx, columns=list(UNIVERSE_UNION))
    signals = strategy.generate_signals(prices)
    # All NaN: no winners → no rebalance emissions; signals should be all NaN
    assert signals.isna().all().all() or (signals == 0.0).any().any() is False


@pytest.mark.smoke
def test_metadata_marks_dynamic_universe():
    s = MomentumSP500()
    meta = s.metadata()
    assert meta["dynamic_universe"] is True
    assert meta["universe_size_union"] == len(UNIVERSE_UNION)
