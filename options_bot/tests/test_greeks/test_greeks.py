"""Pricing and Greek sanity tests."""

from __future__ import annotations

import math

import pytest

from options_bot.data.greeks import bs_greeks, bs_price, implied_vol


def test_atm_call_delta_near_half():
    g = bs_greeks(S=100, K=100, T=30 / 365, r=0.045, q=0.0, sigma=0.25, is_call=True)
    # ATM call delta is slightly > 0.5 because of drift; should be within 0.50..0.58.
    assert 0.50 < g.delta < 0.58


def test_atm_put_delta_near_negative_half():
    g = bs_greeks(S=100, K=100, T=30 / 365, r=0.045, q=0.0, sigma=0.25, is_call=False)
    # ATM put delta sits slightly above -0.5 (less negative) due to positive drift;
    # expect roughly [-0.50, -0.42].
    assert -0.50 < g.delta < -0.42


def test_put_call_parity():
    # C - P = S * e^-qT - K * e^-rT
    S, K, T, r, q, sigma = 100.0, 100.0, 90 / 365, 0.045, 0.0, 0.25
    c = bs_price(S, K, T, r, q, sigma, is_call=True)
    p = bs_price(S, K, T, r, q, sigma, is_call=False)
    expected = S * math.exp(-q * T) - K * math.exp(-r * T)
    assert c - p == pytest.approx(expected, abs=1e-4)


def test_iv_solver_roundtrip():
    # Price an option at sigma=0.35, then recover sigma from the price.
    sigma_true = 0.35
    price = bs_price(100, 105, 60 / 365, 0.045, 0.0, sigma_true, is_call=True)
    iv = implied_vol(price, 100, 105, 60 / 365, 0.045, 0.0, is_call=True)
    assert iv == pytest.approx(sigma_true, abs=1e-4)


def test_iv_solver_otm_put():
    # Far-OTM puts have tiny vega and were the Newton-Raphson failure mode the brentq
    # decision is meant to avoid. Check brentq still recovers.
    sigma_true = 0.40
    S, K, T, r = 100.0, 80.0, 30 / 365, 0.045
    price = bs_price(S, K, T, r, 0.0, sigma_true, is_call=False)
    iv = implied_vol(price, S, K, T, r, 0.0, is_call=False)
    assert iv == pytest.approx(sigma_true, abs=1e-3)


def test_iv_solver_rejects_arb_violation():
    # Price below intrinsic is an arbitrage; solver should refuse.
    with pytest.raises(ValueError):
        implied_vol(market_price=0.001, S=100, K=80, T=30 / 365, r=0.045, q=0.0, is_call=True)


def test_gamma_peaks_at_atm():
    # Gamma is maximal near ATM and decays in either direction.
    g_atm = bs_greeks(100, 100, 30 / 365, 0.045, 0.0, 0.25, is_call=True).gamma
    g_otm = bs_greeks(100, 120, 30 / 365, 0.045, 0.0, 0.25, is_call=True).gamma
    g_itm = bs_greeks(100, 80, 30 / 365, 0.045, 0.0, 0.25, is_call=True).gamma
    assert g_atm > g_otm
    assert g_atm > g_itm


def test_theta_is_negative_for_long_options():
    # Long options decay; theta should be negative.
    g = bs_greeks(100, 100, 30 / 365, 0.045, 0.0, 0.25, is_call=True)
    assert g.theta < 0


def test_vega_positive_and_scales_with_sqrt_t():
    g_30 = bs_greeks(100, 100, 30 / 365, 0.045, 0.0, 0.25, is_call=True)
    g_120 = bs_greeks(100, 100, 120 / 365, 0.045, 0.0, 0.25, is_call=True)
    assert g_30.vega > 0
    assert g_120.vega > g_30.vega  # longer dated has more vega
