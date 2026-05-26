"""Weekly P&L summary task for the AITradeBot.

Originally referenced by the `AITradeBot_WeeklyPnL` Windows scheduled task at the
old path `C:\\Projects\\trading\\AITradingBot\\ci\\weekly_summary_task.py`. The
original script was lost when the project folder was renamed (and `ci/` was
removed), but the historical outputs in `data/reports/weekly/` show the schema
it produced. This is a clean reconstruction targeting that same schema.

Inputs:
  data/reports/trade_journal.csv  — append-only journal of fills

Outputs:
  data/reports/weekly/weekly_summary_YYYYMMDD_HHMMSS.json
  data/reports/weekly/weekly_pnl_chart_YYYYMMDD_HHMMSS.png

Run manually:
  python -m tools.weekly_summary_task          (from ai_trade_bot/)
or
  python tools/weekly_summary_task.py
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent  # ai_trade_bot/
JOURNAL = ROOT / "data" / "reports" / "trade_journal.csv"
OUT_DIR = ROOT / "data" / "reports" / "weekly"

logger = logging.getLogger("weekly_summary_task")


def _load_journal(window_start: datetime) -> pd.DataFrame:
    if not JOURNAL.exists():
        logger.warning("No trade_journal.csv at %s; emitting empty summary.", JOURNAL)
        return pd.DataFrame()

    df = pd.read_csv(JOURNAL)
    if df.empty or "ts" not in df.columns:
        return pd.DataFrame()

    df["ts"] = pd.to_datetime(df["ts"], errors="coerce", utc=True)
    df = df.dropna(subset=["ts", "symbol", "side", "qty"])
    df = df[df["ts"] >= pd.Timestamp(window_start)]
    # Need a price to compute P&L; drop fills with no fill_price (e.g. queued tests).
    df["fill_price"] = pd.to_numeric(df["fill_price"], errors="coerce")
    df = df.dropna(subset=["fill_price"])
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0.0)
    df["side"] = df["side"].astype(str).str.upper()
    return df.sort_values("ts").reset_index(drop=True)


def _fifo_round_trips(df: pd.DataFrame) -> list[dict]:
    """For each symbol, FIFO-match BUYs to SELLs. Return a list of closed round-trips."""
    by_sym_lots: dict[str, deque] = defaultdict(deque)
    trips: list[dict] = []
    for _, r in df.iterrows():
        sym = str(r["symbol"])
        qty = float(r["qty"])
        px = float(r["fill_price"])
        ts = r["ts"]
        if "BUY" in r["side"]:
            by_sym_lots[sym].append([qty, px, ts])
        elif "SELL" in r["side"]:
            remaining = qty
            lots = by_sym_lots[sym]
            while remaining > 1e-9 and lots:
                lot_qty, lot_px, lot_ts = lots[0]
                take = min(lot_qty, remaining)
                pnl = (px - lot_px) * take
                trips.append({
                    "symbol": sym, "qty": take,
                    "entry": lot_px, "exit": px,
                    "open_ts": lot_ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "close_ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "pnl": pnl,
                })
                lot_qty -= take
                remaining -= take
                if lot_qty < 1e-9:
                    lots.popleft()
                else:
                    lots[0][0] = lot_qty
    return trips


def _compute_stats(trips: list[dict]) -> dict:
    if not trips:
        return {
            "total_pnl": 0.0, "trades": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "best": None, "worst": None, "by_symbol": {},
        }
    total_pnl = sum(t["pnl"] for t in trips)
    wins = sum(1 for t in trips if t["pnl"] > 0)
    losses = sum(1 for t in trips if t["pnl"] < 0)
    by_sym: dict[str, dict] = defaultdict(lambda: {"trades": 0, "qty": 0.0, "pnl": 0.0})
    for t in trips:
        s = by_sym[t["symbol"]]
        s["trades"] += 1
        s["qty"] += t["qty"]
        s["pnl"] += t["pnl"]
    best = max(trips, key=lambda t: t["pnl"])
    worst = min(trips, key=lambda t: t["pnl"])
    return {
        "total_pnl": total_pnl,
        "trades": len(trips),
        "wins": wins,
        "losses": losses,
        "win_rate": (wins / len(trips) * 100.0) if trips else 0.0,
        "best": best,
        "worst": worst,
        "by_symbol": dict(by_sym),
    }


def _plot(trips: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not trips:
        plt.figure(figsize=(8, 3))
        plt.text(0.5, 0.5, "No closed trades in window", ha="center", va="center")
        plt.axis("off")
        plt.tight_layout()
        plt.savefig(path, dpi=120)
        plt.close()
        return

    df = pd.DataFrame(trips)
    df["close_ts"] = pd.to_datetime(df["close_ts"])
    daily = df.set_index("close_ts").resample("D")["pnl"].sum()
    plt.figure(figsize=(10, 4))
    colors = ["#4ade80" if v >= 0 else "#f87171" for v in daily.values]
    plt.bar(daily.index, daily.values, color=colors)
    plt.title(f"Daily Realized P&L · {daily.sum():+,.2f} total over {len(df)} trades")
    plt.ylabel("Realized P&L (USD)")
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()
    plt.savefig(path, dpi=120)
    plt.close()


def main(days: int = 7) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=days)

    df = _load_journal(window_start)
    trips = _fifo_round_trips(df)
    stats = _compute_stats(trips)

    ts_label = now.strftime("%Y%m%d_%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / f"weekly_summary_{ts_label}.json"
    png_path  = OUT_DIR / f"weekly_pnl_chart_{ts_label}.png"

    payload = {
        "generated_utc": now.isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": now.isoformat(),
        "stats": stats,
    }
    json_path.write_text(json.dumps(payload, indent=2, default=str))
    _plot(trips, png_path)

    logger.info("Weekly summary written: %s", json_path)
    logger.info("Chart: %s", png_path)
    logger.info("Window: %s -> %s (%d days)", window_start.date(), now.date(), days)
    logger.info("Trades: %d  Wins: %d  Losses: %d  Total P&L: %+.2f",
                stats["trades"], stats["wins"], stats["losses"], stats["total_pnl"])
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=7, help="lookback window in days (default 7)")
    args = p.parse_args()
    sys.exit(main(days=args.days))
