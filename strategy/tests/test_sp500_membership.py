from __future__ import annotations

import pandas as pd
import pytest

from strategy_core.data.sp500_history.membership import (
    full_union_universe,
    membership_info,
    membership_panel,
    n_unique_tickers,
    tickers_at_date,
)


@pytest.mark.smoke
def test_n_unique_tickers_reasonable():
    # File should have ~1200 unique tickers (every member ever 1996+)
    n = n_unique_tickers()
    assert 1000 < n < 2000, f"unexpected ticker count {n}"


@pytest.mark.smoke
def test_tickers_at_date_known_index_size():
    # S&P 500 always has ~500 members on any given recent day
    members = tickers_at_date("2020-01-02")
    assert 490 <= len(members) <= 510, f"unexpected member count {len(members)} for 2020-01-02"


@pytest.mark.smoke
def test_tickers_at_date_includes_pre_delisting():
    """A name like AIG should appear in 2007 but might not in 2026."""
    members_2007 = tickers_at_date("2007-06-01")
    # AIG was definitely in S&P 500 in 2007
    assert "AIG" in members_2007


@pytest.mark.smoke
def test_tickers_at_date_excludes_pre_join():
    """Pre-IPO names shouldn't be in the index. ABNB joined Dec 2020."""
    members_2019 = tickers_at_date("2019-01-02")
    assert "ABNB" not in members_2019


@pytest.mark.smoke
def test_full_union_contains_known_survivors_and_delisted():
    union = full_union_universe("2005-01-01", "2026-01-01")
    # Should contain durable names
    for survivor in ("AAPL", "MSFT", "JNJ"):
        assert survivor in union
    # Should contain notorious delistings
    for delisted in ("WB", "ENRNQ", "ABKFQ"):
        # at least one should be present
        if delisted in union:
            return
    pytest.fail("Union universe missing all expected delisted names — file might be filtered")


@pytest.mark.smoke
def test_membership_panel_shape_and_truth():
    panel = membership_panel("2020-01-01", "2020-01-31")
    assert isinstance(panel.index, pd.DatetimeIndex)
    assert panel.values.dtype == bool
    # All members on a given day should sum to ~500
    daily_counts = panel.sum(axis=1)
    assert all(490 <= n <= 510 for n in daily_counts.values), f"bad daily counts: {daily_counts.tolist()}"


@pytest.mark.smoke
def test_membership_info_known_ticker():
    info = membership_info("AAPL")
    assert info is not None
    start, end = info
    assert start <= pd.Timestamp("2000-01-01")
    # AAPL still active
    assert end is None


@pytest.mark.smoke
def test_membership_info_unknown_returns_none():
    assert membership_info("ZZZNOPE") is None
