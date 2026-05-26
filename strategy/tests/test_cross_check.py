"""Tests for Stooq cross-check; mostly mocked since the live endpoint requires an apikey."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from strategy_core.data.cross_check import StooqAuthRequired, fetch_stooq_close


class _FakeResp:
    def __init__(self, text: str, status: int = 200):
        self.text = text
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.mark.smoke
def test_auth_required_raises():
    body = (
        "Get your apikey:\n"
        "1. Open https://stooq.com/q/d/?s=spy.us&get_apikey\n"
        "2. Enter the captcha code.\n"
    )
    with patch("strategy_core.data.cross_check.requests.get", return_value=_FakeResp(body)):
        with patch.dict("os.environ", {}, clear=True):
            with pytest.raises(StooqAuthRequired):
                fetch_stooq_close("SPY", "2024-01-01", "2024-02-01")


@pytest.mark.smoke
def test_parses_valid_csv():
    body = "Date,Open,High,Low,Close,Volume\n2024-01-02,470.0,472.0,469.0,471.5,1000000\n2024-01-03,471.5,473.0,470.0,472.0,900000\n"
    with patch("strategy_core.data.cross_check.requests.get", return_value=_FakeResp(body)):
        s = fetch_stooq_close("SPY", "2024-01-01", "2024-01-05", apikey="fake")
    assert len(s) == 2
    assert s.iloc[0] == 471.5
    assert s.iloc[-1] == 472.0
