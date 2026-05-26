"""Long straddle strategy tests."""

from __future__ import annotations

from options_bot.regime.detector import Regime, RegimeSnapshot, TrendDirection
from options_bot.strategies.volatility.long_straddle import LongStraddleParams, LongStraddleStrategy


def _event_snapshot(days_to_earnings: int = 3, iv_rank: float = 80.0) -> RegimeSnapshot:
    return RegimeSnapshot(
        symbol="NVDA", regime=Regime.HIGH_IV_EVENT, iv_rank=iv_rank, iv_rank_source="iv_history",
        adx=20.0, ema_slope_pct=0.0, trend_direction=TrendDirection.FLAT,
        rv_20d=0.50, rv_iv_ratio=0.8, days_to_earnings=days_to_earnings,
    )


def test_long_straddle_skips_without_earnings(synthetic_chain_event):
    snap = _event_snapshot(days_to_earnings=20)  # outside 7-day window
    strat = LongStraddleStrategy(LongStraddleParams(earnings_within_days=7))
    assert strat.scan(symbol="NVDA", regime=snap, chain=synthetic_chain_event, risk_free_rate=0.045) is None


def test_long_straddle_skips_wrong_regime(synthetic_chain_event):
    snap = RegimeSnapshot(
        symbol="NVDA", regime=Regime.LOW_IV_RANGING, iv_rank=20.0, iv_rank_source="iv_history",
        adx=15.0, ema_slope_pct=0.0, trend_direction=TrendDirection.FLAT,
        rv_20d=0.20, rv_iv_ratio=1.0, days_to_earnings=3,
    )
    strat = LongStraddleStrategy()
    assert strat.scan(symbol="NVDA", regime=snap, chain=synthetic_chain_event, risk_free_rate=0.045) is None


def test_long_straddle_builds_two_legs_atm(synthetic_chain_event):
    from options_bot.brokers.base import OptionRight
    strat = LongStraddleStrategy()
    proposal = strat.scan(
        symbol="NVDA", regime=_event_snapshot(), chain=synthetic_chain_event, risk_free_rate=0.045,
    )
    assert proposal is not None
    assert len(proposal.legs) == 2
    rights = {leg.contract.right for leg in proposal.legs}
    assert rights == {OptionRight.CALL, OptionRight.PUT}
    # Same strike (true straddle)
    strikes = {leg.contract.strike for leg in proposal.legs}
    assert len(strikes) == 1
    # Net debit (we pay both premiums)
    assert proposal.net_credit_or_debit < 0
