import pandas as pd
import pytest

from strategy_core.data.calendar import (
    is_trading_day,
    next_trading_day,
    prev_trading_day,
    trading_days,
)


@pytest.mark.smoke
def test_known_trading_days_2024():
    # 2024-12-25 was a market holiday (Christmas, Wednesday); 2024-12-24 was a half-day; 2024-12-26 was open.
    days = trading_days("2024-12-20", "2024-12-31")
    s = {pd.Timestamp(d).normalize() for d in days}
    assert pd.Timestamp("2024-12-25") not in s
    assert pd.Timestamp("2024-12-24") in s  # half-day, still a trading day
    assert pd.Timestamp("2024-12-26") in s
    assert pd.Timestamp("2024-12-23") in s


@pytest.mark.smoke
def test_is_trading_day():
    assert is_trading_day("2024-12-23")
    assert not is_trading_day("2024-12-25")  # Christmas
    assert not is_trading_day("2025-01-01")  # New Year


@pytest.mark.smoke
def test_next_and_prev_trading_day_skip_holidays():
    assert next_trading_day("2024-12-24") == pd.Timestamp("2024-12-26")
    assert prev_trading_day("2024-12-26") == pd.Timestamp("2024-12-24")
