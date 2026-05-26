"""Iron condor strategy tests."""

from __future__ import annotations

from options_bot.regime.detector import Regime, RegimeSnapshot, TrendDirection
from options_bot.strategies.premium.iron_condor import IronCondorParams, IronCondorStrategy


def _high_iv_ranging_snapshot(symbol: str = "SPY") -> RegimeSnapshot:
    return RegimeSnapshot(
        symbol=symbol,
        regime=Regime.HIGH_IV_RANGING,
        iv_rank=80.0,
        iv_rank_source="iv_history",
        adx=15.0,
        ema_slope_pct=0.0,
        trend_direction=TrendDirection.FLAT,
        rv_20d=0.20,
        rv_iv_ratio=0.7,
        days_to_earnings=None,
    )


def _trending_snapshot(symbol: str = "SPY") -> RegimeSnapshot:
    return RegimeSnapshot(
        symbol=symbol,
        regime=Regime.LOW_IV_TRENDING,
        iv_rank=20.0,
        iv_rank_source="iv_history",
        adx=35.0,
        ema_slope_pct=0.003,
        trend_direction=TrendDirection.UP,
        rv_20d=0.20,
        rv_iv_ratio=1.2,
        days_to_earnings=None,
    )


def test_iron_condor_skips_wrong_regime(synthetic_chain):
    strat = IronCondorStrategy()
    proposal = strat.scan(
        symbol="SPY", regime=_trending_snapshot(), chain=synthetic_chain, risk_free_rate=0.045,
    )
    assert proposal is None


def test_iron_condor_builds_four_legs_with_credit(synthetic_chain):
    strat = IronCondorStrategy(IronCondorParams(short_delta_min=0.16, short_delta_max=0.30, wing_width=5.0))
    proposal = strat.scan(
        symbol="SPY", regime=_high_iv_ranging_snapshot(), chain=synthetic_chain, risk_free_rate=0.045,
    )
    assert proposal is not None
    assert proposal.strategy_name == "iron_condor"
    assert len(proposal.legs) == 4
    assert proposal.net_credit_or_debit > 0
    # Max loss + credit should equal width per spread: width $5 * 100 = $500.
    assert proposal.max_loss_per_spread + proposal.net_credit_or_debit == 500.0


def test_iron_condor_strikes_at_target_delta(synthetic_chain):
    strat = IronCondorStrategy(IronCondorParams(short_delta_min=0.16, short_delta_max=0.30))
    proposal = strat.scan(
        symbol="SPY", regime=_high_iv_ranging_snapshot(), chain=synthetic_chain, risk_free_rate=0.045,
    )
    assert proposal is not None
    # Short strikes: legs[0] is short put, legs[2] is short call.
    short_put_strike = proposal.legs[0].contract.strike
    short_call_strike = proposal.legs[2].contract.strike
    # Both should be OTM: short put < spot=500, short call > spot.
    assert short_put_strike < 500.0
    assert short_call_strike > 500.0
    # Long wings at the right offsets.
    long_put_strike = proposal.legs[1].contract.strike
    long_call_strike = proposal.legs[3].contract.strike
    assert short_put_strike - long_put_strike == 5.0
    assert long_call_strike - short_call_strike == 5.0
