"""Agent 2: RSI-2 Mean Reversion (Connors).

Thesis: On liquid equity ETFs in an uptrend, short-term oversold conditions tend to
mean-revert. Buy the dip in a bull regime.

Entry: RSI(2) < rsi_entry  AND  close > MA(200)  (only buy in uptrend).
Exit:  close > MA(5)  OR  RSI(2) > rsi_exit  OR  N-day timeout stop.

Position is 100% of allocated capital per trade (single-name backtest).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backtest import BacktestResult, compute_stats, equity_from_trades
from config import BacktestConfig
from data import get_history


def rsi(series: pd.Series, period: int = 2) -> pd.Series:
    delta = series.diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    # Wilder's smoothing
    roll_up = up.ewm(alpha=1 / period, adjust=False).mean()
    roll_down = down.ewm(alpha=1 / period, adjust=False).mean()
    rs = roll_up / roll_down.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def run_rsi2(
    ticker: str = "SPY",
    cfg: BacktestConfig = BacktestConfig(),
    rsi_entry: float = 10.0,
    rsi_exit: float = 70.0,
    ma_trend: int = 200,
    ma_exit: int = 5,
    timeout_days: int = 10,
) -> BacktestResult:
    px = get_history(ticker, cfg.start, cfg.end)
    close = px["close"]
    rsi2 = rsi(close, 2)
    ma200 = close.rolling(ma_trend).mean()
    ma5 = close.rolling(ma_exit).mean()

    in_pos = False
    entry_idx = -1
    entry_px = 0.0
    trades_list = []
    slip = cfg.slippage_bps / 10_000.0

    for i in range(ma_trend, len(px)):
        c = close.iloc[i]
        if not in_pos:
            if rsi2.iloc[i] < rsi_entry and c > ma200.iloc[i]:
                in_pos = True
                entry_idx = i
                entry_px = c * (1 + slip)  # buy at close with slippage
        else:
            held = i - entry_idx
            exit_signal = (c > ma5.iloc[i]) or (rsi2.iloc[i] > rsi_exit) or (held >= timeout_days)
            if exit_signal:
                exit_px = c * (1 - slip)
                pnl_pct = exit_px / entry_px - 1
                trades_list.append({
                    "entry_date": px.index[entry_idx],
                    "exit_date":  px.index[i],
                    "pnl_pct":    pnl_pct,
                    "held":       held,
                })
                in_pos = False

    trades = pd.DataFrame(trades_list)
    equity = equity_from_trades(cfg.starting_cash, trades, px.index)
    days_in_market = trades["held"].sum() if len(trades) else 0
    exposure = days_in_market / max(len(px), 1)
    stats = compute_stats(equity, trades, exposure)
    return BacktestResult(
        name=f"RSI-2 MeanRev [{ticker}] (entry<{rsi_entry}, MA{ma_trend} filter)",
        equity=equity,
        trades=trades,
        stats=stats,
    )


if __name__ == "__main__":
    result = run_rsi2("SPY")
    print(result.summary())
