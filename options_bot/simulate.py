"""Run the engine against Alpaca paper for one session and print a P&L summary.

Usage:
    python simulate.py                    # run until 16:00 ET (or for 1 hour if outside RTH)
    python simulate.py --minutes 30       # run for exactly 30 minutes
    python simulate.py --once             # one scan + one manage tick, then exit

The engine code path is identical to live: no special-casing for "simulation". The only
difference is the bounded duration and the end-of-run summary print.
"""

from __future__ import annotations

import argparse
import asyncio

from options_bot.engine.scheduler import Scheduler
from options_bot.observability.logger import configure_logging, get_logger
from options_bot.observability.metrics import summarize
from options_bot.persistence.db import connect, init_db
from options_bot.settings import get_settings, load_config

log = get_logger(__name__)


async def main_async(duration_seconds: float | None, once: bool) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    init_db(settings.db_path)
    config = load_config()
    scheduler = Scheduler.from_config(settings=settings, config=config)

    log.info("simulate_start", trading_mode=settings.trading_mode,
             universe=config["universe"],
             duration_seconds=duration_seconds, once=once)

    if once:
        await scheduler._scan_tick()        # type: ignore[attr-defined]
        await scheduler._manage_tick()      # type: ignore[attr-defined]
    else:
        await scheduler.run_session(duration_seconds=duration_seconds)

    _print_summary(settings.db_path)


def _print_summary(db_path: str) -> None:
    with connect(db_path) as conn:
        closed = conn.execute(
            "SELECT realized_pnl FROM trades WHERE closed_utc IS NOT NULL AND realized_pnl IS NOT NULL"
        ).fetchall()
        open_count = conn.execute("SELECT COUNT(*) as c FROM trades WHERE closed_utc IS NULL").fetchone()
        equity_rows = conn.execute(
            "SELECT equity FROM account_equity_history ORDER BY ts_utc ASC"
        ).fetchall()
        decision_count = conn.execute("SELECT COUNT(*) as c FROM decisions").fetchone()
        recent_decisions = conn.execute(
            "SELECT ts_utc, symbol, regime, strategy_considered, action, reason "
            "FROM decisions ORDER BY ts_utc DESC LIMIT 10"
        ).fetchall()

    pnls = [float(r["realized_pnl"]) for r in closed]
    equity_curve = [float(r["equity"]) for r in equity_rows]
    summary = summarize(pnls, equity_curve)

    print("\n" + "=" * 70)
    print("SESSION SUMMARY")
    print("=" * 70)
    print(f"Closed trades:        {summary.closed_trades}")
    print(f"Open trades:          {open_count['c']}")
    print(f"Total decisions:      {decision_count['c']}")
    print(f"Win rate:             {summary.win_rate:.1%}")
    print(f"Profit factor:        {summary.profit_factor:.2f}")
    print(f"Total realized P&L:   ${summary.total_realized_pnl:+,.2f}")
    print(f"Avg win / avg loss:   ${summary.avg_win:+,.2f} / ${summary.avg_loss:+,.2f}")
    print(f"Sharpe (daily):       {summary.sharpe_daily:.2f}")
    print(f"Max drawdown:         {summary.max_drawdown:.1%}")
    print("\nRecent decisions:")
    for r in recent_decisions:
        print(f"  {r['ts_utc']} | {r['symbol']:5s} | {r['regime']:20s} | "
              f"{r['strategy_considered']:18s} | {r['action']:6s} | {r['reason'][:80]}")
    print("=" * 70 + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="Run one paper-trading session against Alpaca.")
    ap.add_argument("--minutes", type=float, default=None,
                    help="Run for this many minutes. Defaults to remaining time until 16:00 ET.")
    ap.add_argument("--once", action="store_true",
                    help="One scan tick + one manage tick, then exit. Useful for smoke tests.")
    args = ap.parse_args()
    duration = args.minutes * 60 if args.minutes is not None else None
    asyncio.run(main_async(duration_seconds=duration, once=args.once))


if __name__ == "__main__":
    main()
