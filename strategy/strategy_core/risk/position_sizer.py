"""Position sizing helpers.

v1 keeps this deliberately simple: vol-target portfolio scaling + per-name cap. Kelly
sizing is explicitly out of v1 (over-engineered for our risk levels and adds an
overfitting knob with near-zero benefit).

Strategies that want vol targeting call `scale_weights_to_target_vol` on their raw
weights inside `generate_signals`. The engine itself is sizing-agnostic — it executes
whatever weights the strategy returns, capped by `per_name_cap`.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_ANNUALIZATION = 252


def realized_vol(returns: pd.Series, window: int = 60, annualization: int = DEFAULT_ANNUALIZATION) -> pd.Series:
    return returns.rolling(window=window, min_periods=max(5, window // 4)).std() * np.sqrt(annualization)


def scale_weights_to_target_vol(
    weights: pd.DataFrame,
    returns: pd.DataFrame,
    target_vol: float = 0.10,
    *,
    window: int = 60,
    cap: float = 3.0,
) -> pd.DataFrame:
    """Scale a weight DataFrame so the *ex-ante* portfolio vol approximates `target_vol`.

    Uses a rolling-window estimate of portfolio vol from raw weights and per-ticker
    returns. Caps the scaler at `cap` to prevent leverage explosions in low-vol regimes.
    """
    # Portfolio daily returns under raw weights (lagged by 1 to avoid look-ahead)
    raw_port_ret = (weights.shift(1).fillna(0.0) * returns).sum(axis=1)
    rv = realized_vol(raw_port_ret, window=window)
    scaler = (target_vol / rv).clip(upper=cap).fillna(0.0)
    return weights.multiply(scaler, axis=0)


def apply_per_name_cap(weights: pd.DataFrame, cap: float = 0.10) -> pd.DataFrame:
    """Clip each per-ticker weight to [-cap, +cap]."""
    return weights.clip(lower=-cap, upper=cap)
