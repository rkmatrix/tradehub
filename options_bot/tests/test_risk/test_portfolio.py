"""Portfolio risk tests."""

from __future__ import annotations

from options_bot.risk.portfolio import (
    CircuitState,
    PortfolioGreeks,
    PortfolioLimits,
    check_portfolio_greeks,
    evaluate_circuit_breakers,
)


def _limits() -> PortfolioLimits:
    return PortfolioLimits(
        delta_per_spy_share=0.30,
        vega_per_vol_point_pct=0.005,
        theta_daily_warning_pct=-0.001,
    )


def test_portfolio_delta_within_cap_passes():
    # equity $100k, SPY $500 → delta cap = 0.30 * 100k/500 = 60 shares-equivalent.
    greeks = PortfolioGreeks(net_delta=50.0, net_gamma=0.0, net_vega=0.0, net_theta=0.0)
    report = check_portfolio_greeks(greeks, equity=100_000.0, spy_price=500.0, limits=_limits())
    assert report.delta_ok


def test_portfolio_delta_breach():
    greeks = PortfolioGreeks(net_delta=200.0, net_gamma=0.0, net_vega=0.0, net_theta=0.0)
    report = check_portfolio_greeks(greeks, equity=100_000.0, spy_price=500.0, limits=_limits())
    assert not report.delta_ok


def test_portfolio_vega_cap():
    # vega cap = 0.005 * 100k = $500 per 1-vol move.
    greeks = PortfolioGreeks(net_delta=0.0, net_gamma=0.0, net_vega=600.0, net_theta=0.0)
    report = check_portfolio_greeks(greeks, equity=100_000.0, spy_price=500.0, limits=_limits())
    assert not report.vega_ok


def test_theta_warning():
    # threshold = -0.001 * 100k = -$100; theta of -$200 should warn.
    greeks = PortfolioGreeks(net_delta=0.0, net_gamma=0.0, net_vega=0.0, net_theta=-200.0)
    report = check_portfolio_greeks(greeks, equity=100_000.0, spy_price=500.0, limits=_limits())
    assert report.theta_warn


def test_circuit_breaker_daily():
    state, _ = evaluate_circuit_breakers(
        intraday_pnl_pct=-0.04, weekly_drawdown_pct=0.02,
        daily_loss_limit_pct=0.03, weekly_drawdown_limit_pct=0.08,
    )
    assert state is CircuitState.HALT_NEW_ENTRIES


def test_circuit_breaker_weekly():
    state, _ = evaluate_circuit_breakers(
        intraday_pnl_pct=0.0, weekly_drawdown_pct=0.10,
        daily_loss_limit_pct=0.03, weekly_drawdown_limit_pct=0.08,
    )
    assert state is CircuitState.HALT_ALL


def test_circuit_breaker_ok():
    state, _ = evaluate_circuit_breakers(
        intraday_pnl_pct=-0.01, weekly_drawdown_pct=0.02,
        daily_loss_limit_pct=0.03, weekly_drawdown_limit_pct=0.08,
    )
    assert state is CircuitState.OK
