"""Debit vertical strategy tests."""

from __future__ import annotations

from options_bot.regime.detector import Regime, RegimeSnapshot, TrendDirection
from options_bot.strategies.directional.debit_vertical import DebitVerticalParams, DebitVerticalStrategy


def _trending_up_snapshot(symbol: str = "AAPL") -> RegimeSnapshot:
    return RegimeSnapshot(
        symbol=symbol,
        regime=Regime.LOW_IV_TRENDING,
        iv_rank=20.0,
        iv_rank_source="iv_history",
        adx=30.0,
        ema_slope_pct=0.003,
        trend_direction=TrendDirection.UP,
        rv_20d=0.20,
        rv_iv_ratio=1.2,
        days_to_earnings=None,
    )


def _high_iv_snapshot(symbol: str = "AAPL") -> RegimeSnapshot:
    return RegimeSnapshot(
        symbol=symbol, regime=Regime.HIGH_IV_RANGING, iv_rank=85.0, iv_rank_source="iv_history",
        adx=15.0, ema_slope_pct=0.0, trend_direction=TrendDirection.FLAT,
        rv_20d=0.20, rv_iv_ratio=0.6, days_to_earnings=None,
    )


def test_debit_vertical_skips_wrong_regime(synthetic_chain_directional):
    strat = DebitVerticalStrategy()
    assert strat.scan(symbol="AAPL", regime=_high_iv_snapshot(), chain=synthetic_chain_directional,
                     risk_free_rate=0.045) is None


def test_debit_vertical_bull_call(synthetic_chain_directional):
    strat = DebitVerticalStrategy(DebitVerticalParams(width=5.0))
    proposal = strat.scan(
        symbol="AAPL", regime=_trending_up_snapshot(),
        chain=synthetic_chain_directional, risk_free_rate=0.045,
    )
    assert proposal is not None
    assert len(proposal.legs) == 2
    # Net debit → negative net_credit_or_debit
    assert proposal.net_credit_or_debit < 0
    # Both legs are CALLS for bull call
    from options_bot.brokers.base import OptionRight
    assert all(leg.contract.right is OptionRight.CALL for leg in proposal.legs)
    # Long strike < short strike
    assert proposal.legs[0].contract.strike < proposal.legs[1].contract.strike


def test_debit_vertical_bear_put_when_trending_down(synthetic_chain_directional):
    from options_bot.brokers.base import OptionRight
    snapshot = RegimeSnapshot(
        symbol="AAPL", regime=Regime.LOW_IV_TRENDING, iv_rank=20.0, iv_rank_source="iv_history",
        adx=30.0, ema_slope_pct=-0.003, trend_direction=TrendDirection.DOWN,
        rv_20d=0.20, rv_iv_ratio=1.2, days_to_earnings=None,
    )
    strat = DebitVerticalStrategy()
    proposal = strat.scan(symbol="AAPL", regime=snapshot, chain=synthetic_chain_directional, risk_free_rate=0.045)
    assert proposal is not None
    assert all(leg.contract.right is OptionRight.PUT for leg in proposal.legs)
    # Long put strike > short put strike (we buy higher strike, sell lower)
    assert proposal.legs[0].contract.strike > proposal.legs[1].contract.strike
