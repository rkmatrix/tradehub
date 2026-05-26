"""Concrete vol-targeted variant of `risk_parity_3a`.

Combines two production-grade techniques:
  - Risk parity weighting on SPY + TLT + GLD
  - 10% annualized vol target with [0.3x, 1.5x] scaling
  - 15% drawdown brake (reduces exposure further if synthetic DD exceeds 15%)

Hypothesis: lower realized vol, tighter regime CI (since drawdown protection
narrows the worst-case return distribution).
"""
from __future__ import annotations

from .all_weather_3a import RiskParity3A, UNIVERSE_3A
from ..base import Strategy
from ..overlays.vol_target import VolTargetMixin


class RiskParity3AVolTarget(VolTargetMixin, Strategy):
    UNIVERSE = UNIVERSE_3A
    NAME = "risk_parity_3a_voltarget"
    FAMILY_ID = "risk_parity_3a_voltarget"
    target_vol = 0.10
    vol_window = 60
    scale_min = 0.30
    scale_max = 1.50
    dd_brake_threshold = 0.15
    dd_brake_severity = 0.50

    def __init__(self):
        self._base = RiskParity3A()
