"""Pre-trade gate tests."""

from __future__ import annotations

from datetime import UTC, date, datetime

from options_bot.brokers.base import OptionContract, OptionQuote, OptionRight
from options_bot.risk.pre_trade import (
    LiquidityLimits,
    check_concentration,
    check_leg_liquidity,
    check_per_trade_max_loss,
)


def _quote(spread_pct: float = 0.02, oi: int = 1000, volume: int = 500) -> OptionQuote:
    c = OptionContract(
        occ_symbol="AAPL250516C00150000",
        underlying="AAPL", expiry=date(2025, 5, 16), strike=150.0, right=OptionRight.CALL,
    )
    mid = 5.0
    half = mid * spread_pct / 2.0
    return OptionQuote(
        contract=c, bid=mid - half, ask=mid + half, last=mid,
        bid_size=10, ask_size=10, volume=volume, open_interest=oi, iv=0.3,
        snapshot_ts=datetime.now(UTC),
    )


def test_liquidity_pass():
    q = _quote(spread_pct=0.02, oi=1000, volume=500)
    limits = LiquidityLimits(min_open_interest=500, min_daily_volume=100, max_bid_ask_spread_pct_of_mid=0.05)
    assert check_leg_liquidity(q, limits).passed


def test_liquidity_fail_oi():
    q = _quote(oi=100)
    limits = LiquidityLimits(min_open_interest=500, min_daily_volume=100, max_bid_ask_spread_pct_of_mid=0.05)
    result = check_leg_liquidity(q, limits)
    assert not result.passed
    assert "OI" in result.failed_reasons[0]


def test_liquidity_fail_spread():
    q = _quote(spread_pct=0.10)  # 10% spread, > 5% gate
    limits = LiquidityLimits(min_open_interest=500, min_daily_volume=100, max_bid_ask_spread_pct_of_mid=0.05)
    result = check_leg_liquidity(q, limits)
    assert not result.passed
    assert "spread" in result.failed_reasons[0]


def test_per_trade_max_loss_pass():
    # $1000 max loss on $100k equity at 2% cap = $2000 cap → passes.
    assert check_per_trade_max_loss(1000.0, 100_000.0, 0.02).passed


def test_per_trade_max_loss_fail():
    # $3000 max loss on $100k equity at 2% cap = $2000 cap → fails.
    result = check_per_trade_max_loss(3000.0, 100_000.0, 0.02)
    assert not result.passed
    assert "exceeds cap" in result.failed_reasons[0]


def test_concentration_pass():
    result = check_concentration(
        bucket_name="symbol[AAPL]",
        new_capital_at_risk=5000.0,
        existing_bucket_exposure=8000.0,
        equity=100_000.0,
        max_pct=0.15,   # cap = $15k. existing $8k + new $5k = $13k → passes.
    )
    assert result.passed


def test_concentration_fail():
    result = check_concentration(
        bucket_name="symbol[AAPL]",
        new_capital_at_risk=10000.0,
        existing_bucket_exposure=8000.0,
        equity=100_000.0,
        max_pct=0.15,   # cap = $15k. existing $8k + new $10k = $18k → fails.
    )
    assert not result.passed
