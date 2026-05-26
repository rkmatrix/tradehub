"""Shared helpers for analysis modules."""
from __future__ import annotations

from dataclasses import replace

import pandas as pd

from config import BacktestConfig


def make_cfg(start: str, end: str, base: BacktestConfig | None = None) -> BacktestConfig:
    return replace(base or BacktestConfig(), start=start, end=end)


def has_enough_history(ticker: str, start: str, end: str, min_days: int = 250) -> bool:
    """Quick check via the cache/yf."""
    from data import get_history
    try:
        df = get_history(ticker, start, end)
        return len(df) >= min_days
    except Exception:
        return False


def buy_hold_stats(ticker: str, cfg: BacktestConfig) -> dict:
    from data import get_history
    import numpy as np

    df = get_history(ticker, cfg.start, cfg.end)
    close = df["close"]
    rets = close.pct_change().dropna()
    total = close.iloc[-1] / close.iloc[0] - 1
    n_years = (close.index[-1] - close.index[0]).days / 365.25
    cagr = (1 + total) ** (1 / n_years) - 1 if n_years > 0 else 0.0
    vol = rets.std() * (252 ** 0.5)
    sharpe = (rets.mean() * 252) / (rets.std() * (252 ** 0.5)) if rets.std() > 0 else 0.0
    dd = (close / close.cummax() - 1).min()
    return {"cagr": cagr, "vol": vol, "sharpe": sharpe, "max_dd": dd}
