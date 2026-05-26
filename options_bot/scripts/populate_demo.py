"""Populate ./data/options_bot.db with a realistic demo trade history.

Runs the real engine against the MockBroker through a sequence of regimes and price moves.
After running, point the dashboard at ./data/options_bot.db and you'll see live-looking trades.

Run with:
    python scripts/populate_demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add the repo root to sys.path BEFORE importing tests.* (tests/ isn't a package on install).
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

import asyncio  # noqa: E402

from options_bot.persistence.db import connect, init_db  # noqa: E402
from tests.mock_broker import MockBroker, MockBrokerState  # noqa: E402
from tests.test_integration_end_to_end import (  # noqa: E402
    _build_scheduler,
    _seed_iv_history,
    _set_earnings_for,
)

DEMO_DB = "./data/options_bot.db"


async def main() -> None:
    Path(DEMO_DB).parent.mkdir(parents=True, exist_ok=True)
    # Start with a fresh demo DB so re-running gives clean output
    if Path(DEMO_DB).exists():
        Path(DEMO_DB).unlink()
    init_db(DEMO_DB)

    broker = MockBroker(MockBrokerState(equity=100_000.0))
    # SPY: high IV ranging → iron condor
    broker.set_symbol("SPY", spot=500.0, iv=0.40, bar_volatility=0.004, strike_spacing=5.0)
    _seed_iv_history(DEMO_DB, "SPY", 0.40, 80)
    # AAPL: low IV uptrend → bull call
    broker.set_symbol("AAPL", spot=190.0, iv=0.20, bar_trend_pct=0.005, bar_volatility=0.008, strike_spacing=2.5)
    _seed_iv_history(DEMO_DB, "AAPL", 0.20, 15)
    # MSFT: low IV downtrend → bear put
    broker.set_symbol("MSFT", spot=400.0, iv=0.18, bar_trend_pct=-0.004, bar_volatility=0.008, strike_spacing=5.0)
    _seed_iv_history(DEMO_DB, "MSFT", 0.18, 15)
    # NVDA: high IV pre-earnings → long straddle
    broker.set_symbol("NVDA", spot=120.0, iv=0.65, bar_volatility=0.02, strike_spacing=2.5)
    _seed_iv_history(DEMO_DB, "NVDA", 0.65, 85)
    _set_earnings_for(DEMO_DB, "NVDA", days_out=3)
    # QQQ: indeterminate regime → skip decisions for variety
    broker.set_symbol("QQQ", spot=440.0, iv=0.25, bar_trend_pct=0.001, bar_volatility=0.007, strike_spacing=5.0)
    _seed_iv_history(DEMO_DB, "QQQ", 0.25, 45)
    # IWM: mid-IV trending up → debit vertical
    broker.set_symbol("IWM", spot=210.0, iv=0.22, bar_trend_pct=0.004, bar_volatility=0.009, strike_spacing=2.5)
    _seed_iv_history(DEMO_DB, "IWM", 0.22, 25)

    scheduler = _build_scheduler(DEMO_DB, broker)

    print("=" * 60)
    print("Tick 1 — opening positions across regimes")
    print("=" * 60)
    await scheduler._scan_tick()
    _summarize(DEMO_DB, label="After Tick 1")

    print("\n" + "=" * 60)
    print("Tick 2 — markets move (simulating intraday)")
    print("=" * 60)
    broker.move_spot("AAPL", 196.0)   # AAPL drifts up modestly
    broker.set_iv("SPY", 0.32)        # SPY IV contracts a touch
    broker.move_spot("NVDA", 124.0)   # NVDA volatile
    # Simulate ~30 min later — equity unchanged here (mock broker doesn't mark to market account
    # equity from positions). Just run another management pass.
    await scheduler._manage_tick()
    _summarize(DEMO_DB, label="After Tick 2 management")

    print("\n" + "=" * 60)
    print("Tick 3 — significant moves trigger some exits")
    print("=" * 60)
    broker.set_iv("SPY", 0.22)        # SPY IV crush → condor profits
    broker.move_spot("AAPL", 210.0)   # AAPL rally → bull call profits
    broker.move_spot("NVDA", 154.0)   # NVDA gap up → straddle profits
    broker.move_spot("MSFT", 380.0)   # MSFT continues down → bear put profits
    broker.move_spot("IWM", 200.0)    # IWM stalls → debit vertical loses
    await scheduler._manage_tick()
    _summarize(DEMO_DB, label="After Tick 3 management")

    print("\n" + "=" * 60)
    print(f"Demo DB populated at {Path(DEMO_DB).resolve()}")
    print("Launch the dashboard to browse it:")
    print("    .\\scripts\\run_dashboard.ps1")
    print("=" * 60)


def _summarize(db_path: str, label: str) -> None:
    with connect(db_path) as conn:
        open_n = conn.execute("SELECT COUNT(*) AS c FROM trades WHERE closed_utc IS NULL").fetchone()["c"]
        closed_n = conn.execute("SELECT COUNT(*) AS c FROM trades WHERE closed_utc IS NOT NULL").fetchone()["c"]
        dec_n = conn.execute("SELECT COUNT(*) AS c FROM decisions").fetchone()["c"]
        total_pnl_row = conn.execute("SELECT SUM(realized_pnl) AS t FROM trades WHERE realized_pnl IS NOT NULL").fetchone()
        total_pnl = total_pnl_row["t"] or 0.0
        open_trades = conn.execute(
            "SELECT symbol, strategy, max_loss FROM trades WHERE closed_utc IS NULL"
        ).fetchall()
        closed_trades = conn.execute(
            "SELECT symbol, strategy, exit_reason, realized_pnl FROM trades "
            "WHERE closed_utc IS NOT NULL ORDER BY closed_utc DESC LIMIT 5"
        ).fetchall()
    print(f"\n[{label}]")
    print(f"  Open: {open_n} | Closed: {closed_n} | Decisions: {dec_n} | Realized P&L: ${total_pnl:+,.2f}")
    if open_trades:
        print("  Open positions:")
        for r in open_trades:
            print(f"    - {r['symbol']:5s} {r['strategy']:18s} max_loss=${r['max_loss']:.0f}")
    if closed_trades:
        print("  Recent closes:")
        for r in closed_trades:
            print(f"    - {r['symbol']:5s} {r['strategy']:18s} {r['exit_reason']:25s} "
                  f"pnl=${r['realized_pnl']:+,.2f}")


if __name__ == "__main__":
    asyncio.run(main())
