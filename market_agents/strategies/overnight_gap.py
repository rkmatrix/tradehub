"""Agent 3: Overnight Gap.

Thesis: Equity index ETFs (SPY/QQQ) have historically positive close-to-open returns
on average, with intraday returns roughly flat. Capture overnight, sit out intraday.

Entry: Buy at today's close.
Exit:  Sell at tomorrow's open.
Filters:
  - Skip if VIX > vix_max (avoid blow-up regimes).
  - Skip if today's return < big_down_skip (avoid catching a knife into close).

Backtest is approximated by close[t]->open[t+1] on adjusted data. Slippage applied per side.
"""
from __future__ import annotations

import pandas as pd

from backtest import BacktestResult, compute_stats, equity_from_trades
from config import BacktestConfig
from data import get_history, get_vix


def run_overnight_gap(
    ticker: str = "SPY",
    cfg: BacktestConfig = BacktestConfig(),
    vix_max: float = 30.0,
    big_down_skip: float = -0.02,
) -> BacktestResult:
    px = get_history(ticker, cfg.start, cfg.end)
    vix = get_vix(cfg.start, cfg.end).reindex(px.index, method="ffill")

    today_ret = px["close"].pct_change()
    overnight_ret = px["open"].shift(-1) / px["close"] - 1.0   # close[t] -> open[t+1]

    take_signal = (vix < vix_max) & (today_ret > big_down_skip)

    slip = cfg.slippage_bps / 10_000.0
    realized = (overnight_ret - 2 * slip).where(take_signal)
    realized = realized.dropna()

    trades = pd.DataFrame({
        "entry_date": realized.index,
        "exit_date":  px.index[px.index.searchsorted(realized.index) + 1].astype("datetime64[ns]"),
        "pnl_pct":    realized.values,
    })

    equity = equity_from_trades(cfg.starting_cash, trades, px.index)
    exposure = len(trades) / max(len(px) - 1, 1)
    stats = compute_stats(equity, trades, exposure)
    return BacktestResult(
        name=f"Overnight Gap [{ticker}] (VIX<{vix_max}, skip day<{big_down_skip:.0%})",
        equity=equity,
        trades=trades,
        stats=stats,
    )


if __name__ == "__main__":
    result = run_overnight_gap("SPY")
    print(result.summary())
