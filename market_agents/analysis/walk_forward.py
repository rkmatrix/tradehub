"""Walk-forward validation.

For each test year Y (2018..2025):
  - Train window:  Y-3 to Y-1 (3 years of data).
  - Test window:   Y (1 year, OUT-OF-SAMPLE).
  - Tune one key param on train (pick argmax Sharpe).
  - Run with the tuned param on test; report test stats.

Reports the average and worst OOS Sharpe per strategy. If OOS Sharpe is much
worse than IS Sharpe, the strategy is overfit.
"""
from __future__ import annotations

import pandas as pd

from strategies.overnight_gap import run_overnight_gap
from strategies.rsi2_meanrev import run_rsi2
from strategies.wheel import run_wheel
from .common import make_cfg

PARAM_GRIDS = {
    "Overnight Gap": ("vix_max", [20.0, 25.0, 30.0, 35.0, 100.0]),
    "RSI-2 MR":      ("rsi_entry", [5.0, 7.0, 10.0, 13.0, 15.0]),
    "Wheel":         ("target_delta", [0.20, 0.25, 0.30, 0.35, 0.40]),
}

RUNNERS = {
    "Overnight Gap": run_overnight_gap,
    "RSI-2 MR":      run_rsi2,
    "Wheel":         run_wheel,
}


def _run(name: str, ticker: str, cfg, param_value):
    param_name = PARAM_GRIDS[name][0]
    return RUNNERS[name](ticker, cfg, **{param_name: param_value})


def walk_forward_one(name: str, ticker: str, test_years: list[int]) -> pd.DataFrame:
    param_name, grid = PARAM_GRIDS[name]
    rows = []
    for y in test_years:
        train_cfg = make_cfg(f"{y-3}-01-01", f"{y-1}-12-31")
        test_cfg  = make_cfg(f"{y}-01-01",   f"{y}-12-31")
        best_p, best_sharpe = None, -1e9
        for p in grid:
            try:
                r = _run(name, ticker, train_cfg, p)
                if r.stats["sharpe"] > best_sharpe:
                    best_sharpe = r.stats["sharpe"]
                    best_p = p
            except Exception:
                continue
        if best_p is None:
            continue
        try:
            r_test = _run(name, ticker, test_cfg, best_p)
            rows.append({
                "test_year": y,
                "strategy": name,
                "ticker": ticker,
                param_name: best_p,
                "is_sharpe": best_sharpe,
                "oos_sharpe": r_test.stats["sharpe"],
                "oos_cagr": r_test.stats["cagr"],
                "oos_maxdd": r_test.stats["max_dd"],
                "oos_trades": r_test.stats["n_trades"],
            })
        except Exception:
            continue
    return pd.DataFrame(rows)


def walk_forward_all(tickers: list[str], test_years: list[int] | None = None) -> pd.DataFrame:
    test_years = test_years or list(range(2018, 2026))
    frames = []
    for ticker in tickers:
        for name in RUNNERS:
            frames.append(walk_forward_one(name, ticker, test_years))
    return pd.concat([f for f in frames if not f.empty], ignore_index=True)
