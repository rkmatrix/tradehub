"""Per-agent live performance review.

Reads the SQLite journal, FIFO-matches fills into round-trip trades, computes
realized + unrealized P&L, win rate, and compares each agent to a Buy & Hold
of the same ticker over the same period.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

from live.broker import get_trading_client
from live.journal import DB_PATH


AGENTS = [
    ("OvernightGap", "QQQ",  5_000),
    ("RSI2",         "IWM",  5_000),
    ("Wheel",        "AAPL", 32_000),
]


def _fills(agent: str) -> pd.DataFrame:
    with sqlite3.connect(DB_PATH) as c:
        df = pd.read_sql(
            "SELECT ts, side, filled_qty AS qty, avg_price AS price, status FROM fills "
            "WHERE agent=? ORDER BY id ASC",
            c, params=(agent,),
        )
    if df.empty:
        return df
    df = df[df["status"].str.contains("FILLED", case=False, na=False)]
    df["side_clean"] = df["side"].str.contains("BUY", case=False).map({True: "BUY", False: "SELL"})
    df["ts"] = pd.to_datetime(df["ts"])
    return df


def realized_and_open(agent: str, current_price: float) -> dict:
    """FIFO-match buys to sells; return realized P&L, open position, open cost basis."""
    df = _fills(agent)
    if df.empty:
        return {"realized_pnl": 0.0, "open_qty": 0.0, "open_cost": 0.0,
                "n_round_trips": 0, "wins": 0, "trades": []}
    lots = deque()  # each: (qty_remaining, cost)
    realized = 0.0
    trades = []
    wins = 0

    for _, r in df.iterrows():
        if r["side_clean"] == "BUY":
            lots.append([float(r["qty"]), float(r["price"])])
        else:
            sell_qty = float(r["qty"])
            sell_px = float(r["price"])
            matched_cost = 0.0
            matched_qty = 0.0
            while sell_qty > 1e-9 and lots:
                lot_qty, lot_cost = lots[0]
                take = min(lot_qty, sell_qty)
                matched_cost += take * lot_cost
                matched_qty += take
                lot_qty -= take
                sell_qty -= take
                if lot_qty < 1e-9:
                    lots.popleft()
                else:
                    lots[0][0] = lot_qty
            if matched_qty > 0:
                pnl = sell_px * matched_qty - matched_cost
                realized += pnl
                trades.append({"exit_ts": r["ts"], "qty": matched_qty,
                               "entry_avg": matched_cost / matched_qty, "exit_px": sell_px, "pnl": pnl})
                if pnl > 0:
                    wins += 1

    open_qty = sum(l[0] for l in lots)
    open_cost = sum(l[0] * l[1] for l in lots)
    open_mtm = open_qty * current_price - open_cost
    return {
        "realized_pnl": realized,
        "open_qty": open_qty,
        "open_cost": open_cost,
        "open_mtm": open_mtm,
        "n_round_trips": len(trades),
        "wins": wins,
        "trades": trades,
    }


def buy_hold_pnl(symbol: str, since: datetime, allocated_capital: float) -> tuple[float, float]:
    """If the agent's allocation had been put into Buy & Hold from `since` to now, what's the P&L?"""
    df = yf.download(symbol, start=since.strftime("%Y-%m-%d"),
                     end=datetime.now().strftime("%Y-%m-%d"),
                     auto_adjust=True, progress=False)
    if df.empty:
        return 0.0, 0.0
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)
    p0 = float(df["close"].iloc[0])
    p1 = float(df["close"].iloc[-1])
    bh_ret = p1 / p0 - 1
    return allocated_capital * bh_ret, bh_ret


def current_price(symbol: str) -> float:
    df = yf.download(symbol, period="5d", auto_adjust=True, progress=False)
    if df.empty:
        return 0.0
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)
    return float(df["close"].iloc[-1])


def first_fill_date(agent: str) -> datetime | None:
    df = _fills(agent)
    return df["ts"].min().to_pydatetime() if not df.empty else None


def main():
    print("=" * 80)
    print("Weekly Performance Review")
    print("=" * 80)
    print(f"Generated:  {datetime.now().isoformat(timespec='seconds')}\n")

    grand_realized = 0.0
    grand_open_mtm = 0.0
    grand_bh = 0.0

    for agent, symbol, cap in AGENTS:
        print(f"--- {agent} on {symbol} (allocated ${cap:,.0f}) ---")
        px_now = current_price(symbol)
        stats = realized_and_open(agent, px_now)
        first = first_fill_date(agent)

        if first is None and stats["n_round_trips"] == 0 and stats["open_qty"] == 0:
            print("  No fills yet.\n")
            continue

        win_rate = stats["wins"] / stats["n_round_trips"] if stats["n_round_trips"] else 0.0
        total_pnl = stats["realized_pnl"] + stats.get("open_mtm", 0.0)
        pnl_pct = total_pnl / cap if cap > 0 else 0.0

        print(f"  Since first fill: {first.date() if first else 'n/a'}")
        print(f"  Round-trip trades:      {stats['n_round_trips']}  (wins {stats['wins']})  win-rate {win_rate:.0%}")
        print(f"  Realized P&L:           ${stats['realized_pnl']:+,.2f}")
        print(f"  Open position:          {stats['open_qty']:.4f} {symbol}  (cost ${stats['open_cost']:,.2f}, MTM ${stats.get('open_mtm',0):+,.2f})")
        print(f"  Total agent P&L:        ${total_pnl:+,.2f}  ({pnl_pct:+.2%} of allocated)")

        if first:
            bh_pnl, bh_ret = buy_hold_pnl(symbol, first, cap)
            delta = total_pnl - bh_pnl
            print(f"  Buy&Hold {symbol} same period: ${bh_pnl:+,.2f}  ({bh_ret:+.2%})")
            print(f"  Agent vs B&H:           ${delta:+,.2f}  ({'OUTperformed' if delta>=0 else 'UNDERperformed'})")
            grand_bh += bh_pnl
        grand_realized += stats["realized_pnl"]
        grand_open_mtm += stats.get("open_mtm", 0.0)
        print()

    print("-" * 80)
    print(f"All agents combined:  realized ${grand_realized:+,.2f}  + open MTM ${grand_open_mtm:+,.2f}  "
          f"=  ${grand_realized+grand_open_mtm:+,.2f}")
    print(f"Combined B&H benchmark over same windows: ${grand_bh:+,.2f}")
    print()

    # Live account snapshot
    client = get_trading_client()
    a = client.get_account()
    print(f"Live Alpaca paper account: equity ${float(a.equity):,.2f}  cash ${float(a.cash):,.2f}")


if __name__ == "__main__":
    main()
