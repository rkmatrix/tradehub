"""Run each strategy across multiple tickers on a fixed long window."""
from __future__ import annotations

import pandas as pd

from .common import make_cfg, buy_hold_stats, has_enough_history
from .regimes import STRATEGIES


def run_multi_ticker(tickers: list[str], start: str = "2010-01-01", end: str = "2025-12-31") -> pd.DataFrame:
    rows = []
    for ticker in tickers:
        if not has_enough_history(ticker, start, end, min_days=500):
            continue
        cfg = make_cfg(start, end)
        bh = buy_hold_stats(ticker, cfg)
        rows.append({
            "ticker": ticker, "strategy": "Buy & Hold",
            "cagr": bh["cagr"], "sharpe": bh["sharpe"], "max_dd": bh["max_dd"],
            "n_trades": 0,
        })
        for strat_name, runner in STRATEGIES.items():
            try:
                res = runner(ticker, cfg)
                s = res.stats
                rows.append({
                    "ticker": ticker, "strategy": strat_name,
                    "cagr": s["cagr"], "sharpe": s["sharpe"], "max_dd": s["max_dd"],
                    "n_trades": s["n_trades"],
                    "exposure": s["exposure"],
                })
            except Exception as e:
                rows.append({"ticker": ticker, "strategy": strat_name, "error": str(e)})
    return pd.DataFrame(rows)
