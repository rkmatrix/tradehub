import numpy as np
import pandas as pd
import pytest

from strategy_core.data.corporate_actions import adjusted_frame


def _make_unadj(prices, dividends=None, splits=None):
    n = len(prices)
    idx = pd.bdate_range("2024-01-02", periods=n)
    dividends = dividends or [0.0] * n
    splits = splits or [0.0] * n
    df = pd.DataFrame(
        {
            "Open": prices,
            "High": prices,
            "Low": prices,
            "Close": prices,
            "Volume": [1000.0] * n,
            "Dividends": dividends,
            "Stock Splits": splits,
        },
        index=idx,
    )
    return df


@pytest.mark.smoke
def test_no_actions_means_no_adjustment():
    unadj = _make_unadj([100.0, 101.0, 102.0, 103.0])
    adj = adjusted_frame(unadj)
    np.testing.assert_allclose(adj["Close"].to_numpy(), unadj["Close"].to_numpy())
    np.testing.assert_allclose(adj["Volume"].to_numpy(), unadj["Volume"].to_numpy())


@pytest.mark.smoke
def test_split_adjusts_prior_prices_and_volume():
    # 2-for-1 split on day 2 (index position 1)
    unadj = _make_unadj([100.0, 50.0, 51.0, 52.0], splits=[0.0, 2.0, 0.0, 0.0])
    adj = adjusted_frame(unadj)
    # Day 0 close (before split) should be divided by split ratio
    assert adj["Close"].iloc[0] == pytest.approx(50.0)
    # Day 1 (split day) and later: factor is 1.0 (events after t, exclusive)
    assert adj["Close"].iloc[1] == pytest.approx(50.0)
    assert adj["Close"].iloc[2] == pytest.approx(51.0)
    # Volume should be doubled before split (1000 -> 2000)
    assert adj["Volume"].iloc[0] == pytest.approx(2000.0)
    assert adj["Volume"].iloc[1] == pytest.approx(1000.0)


@pytest.mark.smoke
def test_dividend_adjusts_prior_prices():
    # $1.00 dividend on day 2 (index 1), prev close was 100
    # Factor for days < 1: (1 - 1/100) = 0.99
    unadj = _make_unadj([100.0, 99.0, 99.5, 100.0], dividends=[0.0, 1.0, 0.0, 0.0])
    adj = adjusted_frame(unadj)
    assert adj["Close"].iloc[0] == pytest.approx(99.0)
    assert adj["Close"].iloc[1] == pytest.approx(99.0)
    assert adj["Close"].iloc[2] == pytest.approx(99.5)
    # Volume unaffected by dividends
    assert adj["Volume"].iloc[0] == pytest.approx(1000.0)


@pytest.mark.smoke
def test_missing_column_raises():
    df = pd.DataFrame({"Close": [100.0]}, index=[pd.Timestamp("2024-01-02")])
    with pytest.raises(ValueError, match="missing required columns"):
        adjusted_frame(df)
