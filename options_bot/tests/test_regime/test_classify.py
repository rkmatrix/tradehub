"""Regime classification tests with synthetic scalar inputs."""

from __future__ import annotations

from options_bot.regime.detector import Regime, RegimeInputs, classify


def test_classify_high_iv_event():
    # High IV + earnings in 5 days → HIGH_IV_EVENT regardless of ADX.
    r = classify(RegimeInputs(iv_rank=80, adx=20, days_to_earnings=5, rv_iv_ratio=None))
    assert r is Regime.HIGH_IV_EVENT


def test_classify_high_iv_ranging():
    # High IV + low ADX (ranging) + no earnings nearby.
    r = classify(RegimeInputs(iv_rank=80, adx=15, days_to_earnings=30, rv_iv_ratio=None))
    assert r is Regime.HIGH_IV_RANGING


def test_classify_low_iv_trending():
    r = classify(RegimeInputs(iv_rank=20, adx=30, days_to_earnings=None, rv_iv_ratio=None))
    assert r is Regime.LOW_IV_TRENDING


def test_classify_low_iv_ranging():
    r = classify(RegimeInputs(iv_rank=20, adx=15, days_to_earnings=None, rv_iv_ratio=None))
    assert r is Regime.LOW_IV_RANGING


def test_classify_indeterminate_midband():
    # Mid IV + low ADX → INDETERMINATE (no clear regime signal).
    r = classify(RegimeInputs(iv_rank=50, adx=15, days_to_earnings=None, rv_iv_ratio=None))
    assert r is Regime.INDETERMINATE


def test_classify_high_iv_trending_with_earnings_uses_event():
    # Even if ADX is high, high IV + earnings still routes to event regime.
    r = classify(RegimeInputs(iv_rank=85, adx=35, days_to_earnings=3, rv_iv_ratio=None))
    assert r is Regime.HIGH_IV_EVENT
