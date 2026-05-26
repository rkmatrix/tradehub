"""Test each strategy across distinct market regimes."""
from __future__ import annotations

import pandas as pd

from strategies.overnight_gap import run_overnight_gap
from strategies.rsi2_meanrev import run_rsi2
from strategies.wheel import run_wheel
from .common import make_cfg, buy_hold_stats, has_enough_history

REGIMES = {
    "Crisis 2000-2009 (dotcom+GFC)": ("2000-01-01", "2009-12-31"),
    "Recovery 2010-2014":            ("2010-01-01", "2014-12-31"),
    "Bull Run 2015-2019":            ("2015-01-01", "2019-12-31"),
    "Recent 2020-2025":              ("2020-01-01", "2025-12-31"),
}

STRATEGIES = {
    "Overnight Gap": run_overnight_gap,
    "RSI-2 MR":      run_rsi2,
    "Wheel":         run_wheel,
}


def run_regime_sweep(tickers: list[str]) -> pd.DataFrame:
    rows = []
    for ticker in tickers:
        for regime_name, (start, end) in REGIMES.items():
            if not has_enough_history(ticker, start, end, min_days=200):
                continue
            cfg = make_cfg(start, end)
            bh = buy_hold_stats(ticker, cfg)
            rows.append({
                "ticker": ticker, "regime": regime_name, "strategy": "Buy & Hold",
                "cagr": bh["cagr"], "sharpe": bh["sharpe"], "max_dd": bh["max_dd"],
                "n_trades": 0,
            })
            for strat_name, runner in STRATEGIES.items():
                try:
                    res = runner(ticker, cfg)
                    s = res.stats
                    rows.append({
                        "ticker": ticker, "regime": regime_name, "strategy": strat_name,
                        "cagr": s["cagr"], "sharpe": s["sharpe"], "max_dd": s["max_dd"],
                        "n_trades": s["n_trades"],
                    })
                except Exception as e:
                    rows.append({
                        "ticker": ticker, "regime": regime_name, "strategy": strat_name,
                        "cagr": None, "sharpe": None, "max_dd": None, "n_trades": 0,
                        "error": str(e),
                    })
    return pd.DataFrame(rows)
