"""
Opening Range Strategy -- Historical Backtester
Fetches 1-minute data via yfinance, replays each trading day through the
full 7-layer strategy stack, outputs detailed performance metrics.
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from collections import defaultdict
from datetime import datetime, date, time as dtime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

import yaml

from ai.strategies.opening_range_strategy import OpeningRangeStrategy, ORTradeSignal
from ai.strategies.or_intelligence.smart_exit import SmartExitManager, ExitAction
from ai.strategies.or_intelligence.range_engine import RangeEngine
from ai.strategies.or_intelligence.breakout_detector import BreakoutDetector

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
logger = logging.getLogger("OR_Backtest")
logger.setLevel(logging.INFO)


def load_config() -> dict:
    cfg_path = project_root / "configs" / "opening_range.yaml"
    with open(cfg_path, "r") as f:
        raw = yaml.safe_load(f)
    return raw.get("opening_range", raw)


def fetch_1m_data(symbol: str, start: str, end: str) -> Optional[pd.DataFrame]:
    import yfinance as yf

    start_dt = pd.Timestamp(start)
    end_dt = pd.Timestamp(end)

    all_data = []
    current = start_dt

    while current < end_dt:
        chunk_end = min(current + timedelta(days=5), end_dt)
        try:
            ticker = yf.Ticker(symbol)
            df = ticker.history(
                start=current.strftime("%Y-%m-%d"),
                end=chunk_end.strftime("%Y-%m-%d"),
                interval="1m",
            )
            if df is not None and not df.empty:
                all_data.append(df)
        except Exception as e:
            logger.warning("Failed to fetch %s %s-%s: %s", symbol, current, chunk_end, e)
        current = chunk_end

    if not all_data:
        return None

    df = pd.concat(all_data)
    df = df[~df.index.duplicated(keep="first")]
    df.columns = [c.lower() for c in df.columns]
    df = df.sort_index()
    return df


def fetch_daily_data(symbol: str, lookback_days: int = 60) -> Optional[pd.DataFrame]:
    import yfinance as yf
    try:
        ticker = yf.Ticker(symbol)
        df = ticker.history(period=f"{lookback_days}d", interval="1d")
        if df is None or df.empty:
            return None
        df.columns = [c.lower() for c in df.columns]
        return df
    except Exception:
        return None


def compute_atr(df: pd.DataFrame, period: int = 14) -> float:
    if len(df) < period + 1:
        return float((df["high"] - df["low"]).mean())
    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    tr_list = []
    for i in range(1, len(high)):
        tr = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        tr_list.append(tr)
    return float(np.mean(tr_list[-period:]))


def split_by_trading_day(df: pd.DataFrame) -> Dict[date, pd.DataFrame]:
    days = {}
    for ts, row in df.iterrows():
        day = ts.date() if hasattr(ts, "date") else ts
        if day not in days:
            days[day] = []
        days[day].append({"ts": ts, **row.to_dict()})

    result = {}
    for day, rows in days.items():
        result[day] = pd.DataFrame(rows)
    return result


class BacktestTrade:
    def __init__(self):
        self.symbol: str = ""
        self.date: str = ""
        self.direction: str = ""
        self.entry_price: float = 0
        self.exit_price: float = 0
        self.stop_loss: float = 0
        self.position_size: float = 0
        self.setup_grade: str = ""
        self.confidence: float = 0
        self.pnl: float = 0
        self.r_multiple: float = 0
        self.exit_reason: str = ""
        self.entry_time: str = ""
        self.exit_time: str = ""
        self.hold_bars: int = 0


def backtest_day(
    day_bars: List[dict],
    strategy: OpeningRangeStrategy,
    exit_mgr: SmartExitManager,
    equity: float,
) -> List[BacktestTrade]:
    trades: List[BacktestTrade] = []

    if not day_bars:
        return trades

    first_ts = day_bars[0].get("ts", None)
    strategy.set_account_equity(equity)
    strategy.set_open_positions(0)
    strategy.reset_daily()
    strategy.on_market_open()

    for i, bar in enumerate(day_bars):
        ts = bar.get("ts")
        if ts and hasattr(ts, "time"):
            current_time = ts.time()
        else:
            minutes = 9 * 60 + 30 + i
            h, m = divmod(minutes, 60)
            current_time = dtime(min(h, 15), m)

        bar_dict = {
            "open": bar.get("open", 0),
            "high": bar.get("high", 0),
            "low": bar.get("low", 0),
            "close": bar.get("close", 0),
            "volume": bar.get("volume", 0),
        }

        for sym in strategy.symbols:
            signal = strategy.on_bar(sym, bar_dict, current_time)

            if signal:
                exit_mgr.open_position(
                    symbol=signal.symbol,
                    direction=signal.direction,
                    entry_price=signal.entry_price,
                    stop_loss=signal.stop_loss,
                    total_shares=signal.position_size,
                )

                trade = BacktestTrade()
                trade.symbol = signal.symbol
                trade.date = str(first_ts.date()) if first_ts and hasattr(first_ts, "date") else ""
                trade.direction = signal.direction
                trade.entry_price = signal.entry_price
                trade.stop_loss = signal.stop_loss
                trade.position_size = signal.position_size
                trade.setup_grade = signal.setup_grade
                trade.confidence = signal.confidence
                trade.entry_time = str(current_time)
                trades.append(trade)

        for sym in list(exit_mgr.get_all_positions().keys()):
            actions = exit_mgr.check_exits(sym, bar_dict)
            for act in actions:
                if act.shares_to_close > 0:
                    for t in trades:
                        if t.symbol == sym and t.exit_price == 0:
                            t.exit_price = act.exit_price
                            t.exit_reason = act.reason
                            t.exit_time = str(current_time)
                            t.hold_bars = exit_mgr.get_position(sym).bars_since_entry if exit_mgr.get_position(sym) else i
                            if t.direction == "LONG":
                                t.pnl = (t.exit_price - t.entry_price) * t.position_size
                            else:
                                t.pnl = (t.entry_price - t.exit_price) * t.position_size
                            risk_per = abs(t.entry_price - t.stop_loss) or t.entry_price * 0.005
                            if t.direction == "LONG":
                                t.r_multiple = (t.exit_price - t.entry_price) / risk_per
                            else:
                                t.r_multiple = (t.entry_price - t.exit_price) / risk_per
                            break

    last_bar = day_bars[-1] if day_bars else {}
    close_price = last_bar.get("close", 0)
    close_actions = exit_mgr.close_all({sym: close_price for sym in strategy.symbols})
    for act in close_actions:
        for t in trades:
            if t.symbol == act.symbol and t.exit_price == 0:
                t.exit_price = act.exit_price
                t.exit_reason = "EOD force close"
                if t.direction == "LONG":
                    t.pnl = (t.exit_price - t.entry_price) * t.position_size
                else:
                    t.pnl = (t.entry_price - t.exit_price) * t.position_size
                risk_per = abs(t.entry_price - t.stop_loss) or t.entry_price * 0.005
                if t.direction == "LONG":
                    t.r_multiple = (t.exit_price - t.entry_price) / risk_per
                else:
                    t.r_multiple = (t.entry_price - t.exit_price) / risk_per

    return trades


def print_results(all_trades: List[BacktestTrade], symbols: List[str]):
    if not all_trades:
        print("\nNo trades generated.")
        return

    completed = [t for t in all_trades if t.exit_price > 0]
    if not completed:
        print("\nNo completed trades.")
        return

    wins = [t for t in completed if t.pnl > 0]
    losses = [t for t in completed if t.pnl <= 0]

    total_pnl = sum(t.pnl for t in completed)
    win_pnl = sum(t.pnl for t in wins) if wins else 0
    loss_pnl = abs(sum(t.pnl for t in losses)) if losses else 0

    win_rate = len(wins) / len(completed) * 100 if completed else 0
    pf = win_pnl / loss_pnl if loss_pnl > 0 else float("inf")
    avg_r = np.mean([t.r_multiple for t in completed])
    avg_win_r = np.mean([t.r_multiple for t in wins]) if wins else 0
    avg_loss_r = np.mean([t.r_multiple for t in losses]) if losses else 0

    equity_curve = []
    running = 0
    peak = 0
    max_dd = 0
    for t in completed:
        running += t.pnl
        equity_curve.append(running)
        peak = max(peak, running)
        dd = peak - running
        max_dd = max(max_dd, dd)

    print("\n" + "=" * 70)
    print("  OPENING RANGE BACKTEST RESULTS")
    print("=" * 70)
    print(f"  Total Trades:      {len(completed)}")
    print(f"  Wins:              {len(wins)} ({win_rate:.1f}%)")
    print(f"  Losses:            {len(losses)}")
    print(f"  Total P&L:         ${total_pnl:,.2f}")
    print(f"  Profit Factor:     {pf:.2f}" if pf != float("inf") else "  Profit Factor:     INF")
    print(f"  Average R:         {avg_r:+.2f}R")
    print(f"  Avg Winner:        {avg_win_r:+.2f}R")
    print(f"  Avg Loser:         {avg_loss_r:.2f}R")
    print(f"  Max Drawdown:      ${max_dd:,.2f}")
    print()

    print("  Per-Grade Breakdown:")
    for grade in ["A", "B", "C", "F"]:
        gt = [t for t in completed if t.setup_grade == grade]
        if gt:
            gw = sum(1 for t in gt if t.pnl > 0)
            wr = gw / len(gt) * 100
            gpnl = sum(t.pnl for t in gt)
            print(f"    {grade}: {len(gt)} trades, {wr:.0f}% win rate, ${gpnl:,.2f}")

    print()
    print("  Per-Symbol Breakdown:")
    for sym in symbols:
        st = [t for t in completed if t.symbol == sym]
        if st:
            sw = sum(1 for t in st if t.pnl > 0)
            wr = sw / len(st) * 100
            spnl = sum(t.pnl for t in st)
            print(f"    {sym}: {len(st)} trades, {wr:.0f}% win rate, ${spnl:,.2f}")

    print("=" * 70)


def save_csv(trades: List[BacktestTrade], output_path: str):
    with open(output_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "date", "symbol", "direction", "entry_price", "exit_price",
            "stop_loss", "pnl", "r_multiple", "setup_grade", "confidence",
            "exit_reason", "entry_time", "exit_time", "hold_bars", "position_size",
        ])
        for t in trades:
            writer.writerow([
                t.date, t.symbol, t.direction, f"{t.entry_price:.2f}",
                f"{t.exit_price:.2f}", f"{t.stop_loss:.2f}", f"{t.pnl:.2f}",
                f"{t.r_multiple:.2f}", t.setup_grade, f"{t.confidence:.2f}",
                t.exit_reason, t.entry_time, t.exit_time, t.hold_bars,
                f"{t.position_size:.0f}",
            ])
    logger.info("Trade log saved to %s", output_path)


def main():
    parser = argparse.ArgumentParser(description="Opening Range Strategy Backtester")
    parser.add_argument("--symbol", default="SPY", help="Symbol to backtest (default: SPY)")
    parser.add_argument("--start", default=None, help="Start date YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="End date YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=10, help="Number of trading days to backtest")
    parser.add_argument("--equity", type=float, default=100000, help="Starting equity")
    parser.add_argument("--output", default=None, help="Output CSV path")
    args = parser.parse_args()

    config = load_config()
    config["symbols"] = [args.symbol]

    if args.end:
        end_date = args.end
    else:
        end_date = datetime.now().strftime("%Y-%m-%d")
    if args.start:
        start_date = args.start
    else:
        start_date = (datetime.now() - timedelta(days=args.days + 5)).strftime("%Y-%m-%d")

    logger.info("Fetching 1m data for %s from %s to %s...", args.symbol, start_date, end_date)
    df = fetch_1m_data(args.symbol, start_date, end_date)
    if df is None or df.empty:
        print(f"No data available for {args.symbol}")
        return

    daily_df = fetch_daily_data(args.symbol, lookback_days=60)
    atr = 0
    avg_vol = 0
    if daily_df is not None and len(daily_df) > 14:
        atr = compute_atr(daily_df)
        avg_vol = float(daily_df["volume"].tail(20).mean()) / 390

    days = split_by_trading_day(df)
    logger.info("Found %d trading days", len(days))

    all_trades: List[BacktestTrade] = []
    equity = args.equity

    for day_date in sorted(days.keys()):
        day_df = days[day_date]
        bars = day_df.to_dict("records")

        if len(bars) < 10:
            continue

        strategy = OpeningRangeStrategy(config)
        exit_mgr = SmartExitManager(config)

        strategy.range_engine.set_reference_data(args.symbol, atr, avg_vol)
        strategy.breakout_detector.set_avg_volume(args.symbol, avg_vol)

        day_trades = backtest_day(bars, strategy, exit_mgr, equity)
        for t in day_trades:
            t.symbol = args.symbol
            t.date = str(day_date)
        all_trades.extend(day_trades)

        day_pnl = sum(t.pnl for t in day_trades if t.exit_price > 0)
        equity += day_pnl

        if day_trades:
            logger.info(
                "Day %s: %d trades, P&L=$%.2f, equity=$%.2f",
                day_date, len(day_trades), day_pnl, equity,
            )

    print_results(all_trades, [args.symbol])

    if args.output:
        save_csv(all_trades, args.output)
    else:
        out_path = project_root / "data" / "logs" / f"backtest_{args.symbol}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        save_csv(all_trades, str(out_path))


if __name__ == "__main__":
    main()
