"""Vectorized backtest engine. Takes a returns series (per-trade or per-day) and computes stats."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class BacktestResult:
    name: str
    equity: pd.Series          # equity curve indexed by date
    trades: pd.DataFrame       # one row per trade (entry, exit, pnl_pct)
    stats: dict

    def summary(self) -> str:
        s = self.stats
        return (
            f"=== {self.name} ===\n"
            f"  Period:        {self.equity.index[0].date()} -> {self.equity.index[-1].date()}\n"
            f"  Trades:        {s['n_trades']}\n"
            f"  Win rate:      {s['win_rate']:.1%}\n"
            f"  Avg trade:     {s['avg_trade']:.3%}\n"
            f"  Total return:  {s['total_return']:.1%}\n"
            f"  CAGR:          {s['cagr']:.1%}\n"
            f"  Volatility:    {s['vol']:.1%}\n"
            f"  Sharpe:        {s['sharpe']:.2f}\n"
            f"  Max drawdown:  {s['max_dd']:.1%}\n"
            f"  Exposure:      {s['exposure']:.1%}\n"
        )


def compute_stats(equity: pd.Series, trades: pd.DataFrame, exposure: float) -> dict:
    rets = equity.pct_change().dropna()
    total_return = equity.iloc[-1] / equity.iloc[0] - 1
    n_years = (equity.index[-1] - equity.index[0]).days / 365.25
    cagr = (1 + total_return) ** (1 / n_years) - 1 if n_years > 0 else 0.0
    vol = rets.std() * np.sqrt(252)
    sharpe = (rets.mean() * 252) / (rets.std() * np.sqrt(252)) if rets.std() > 0 else 0.0
    running_max = equity.cummax()
    dd = (equity / running_max - 1).min()
    win_rate = (trades["pnl_pct"] > 0).mean() if len(trades) else 0.0
    avg_trade = trades["pnl_pct"].mean() if len(trades) else 0.0
    return {
        "n_trades": len(trades),
        "win_rate": win_rate,
        "avg_trade": avg_trade,
        "total_return": total_return,
        "cagr": cagr,
        "vol": vol,
        "sharpe": sharpe,
        "max_dd": dd,
        "exposure": exposure,
    }


def equity_from_trades(starting_cash: float, trades: pd.DataFrame, index: pd.DatetimeIndex) -> pd.Series:
    """Build daily equity curve from a trade list with columns: exit_date, pnl_pct.
    Equity compounds at each trade exit; flat between trades."""
    equity = pd.Series(starting_cash, index=index, dtype=float)
    cash = starting_cash
    sorted_trades = trades.sort_values("exit_date")
    last_idx = 0
    for _, t in sorted_trades.iterrows():
        exit_date = pd.Timestamp(t["exit_date"])
        cash *= 1 + t["pnl_pct"]
        equity.loc[exit_date:] = cash
    return equity
