"""The paper-only constraint MUST be impossible to bypass.

We assert:
- TRADING_MODE=live raises at settings construction.
- The endpoint guard refuses non-paper hostnames.
"""

from __future__ import annotations

import pytest

from options_bot.settings import LiveTradingBlockedError, Settings, assert_paper_only


def test_settings_refuses_live_mode():
    with pytest.raises(LiveTradingBlockedError):
        Settings(trading_mode="live")


def test_settings_refuses_unknown_mode():
    with pytest.raises(LiveTradingBlockedError):
        Settings(trading_mode="prod")


def test_assert_paper_only_accepts_paper_endpoint():
    assert_paper_only("https://paper-api.alpaca.markets")
    assert_paper_only("https://data.alpaca.markets")
    assert_paper_only("https://sandbox.example.com")


def test_assert_paper_only_refuses_live_endpoint():
    with pytest.raises(LiveTradingBlockedError):
        assert_paper_only("https://api.alpaca.markets")
    with pytest.raises(LiveTradingBlockedError):
        assert_paper_only("https://api.tastyworks.com")
