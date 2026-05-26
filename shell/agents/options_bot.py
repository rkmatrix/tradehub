"""Adapter: options_bot. Reads options_bot/data/options_bot.db directly via sqlite3."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from shell.agents.base import (
    ActivityRow,
    AgentSnapshot,
    EquityPoint,
    Health,
    KPI,
    classify_freshness,
)


TRADEHUB_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = TRADEHUB_ROOT / "options_bot" / "data" / "options_bot.db"


class OptionsBotAgent:
    id = "options_bot"
    name = "Options Bot"
    accent = "#00e5a0"
    logo = "OB"
    description = (
        "Regime-based US equity options paper trader (iron condor, debit vertical, long straddle)."
    )
    native_url = "http://127.0.0.1:5054"

    def snapshot(self) -> AgentSnapshot:
        if not DB_PATH.exists():
            return AgentSnapshot(
                health=Health(status="no_data", error=f"DB not found at {DB_PATH}"),
                notes=["Click ▶ Run one tick on the native dashboard to populate."],
            )
        try:
            with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0) as conn:
                conn.row_factory = sqlite3.Row
                return _build_snapshot(conn)
        except Exception as e:
            return AgentSnapshot(health=Health(status="offline", error=str(e)))


def _is_dashboard_up() -> bool:
    """Return True if the Streamlit dashboard is reachable."""
    from urllib.request import urlopen
    from urllib.error import URLError
    try:
        urlopen("http://127.0.0.1:5054", timeout=1.5)
        return True
    except Exception:
        return False


def _build_snapshot(conn: sqlite3.Connection) -> AgentSnapshot:
    last_ts = _last_decision_ts(conn)
    status, mins = classify_freshness(last_ts, live_within_min=15, stale_within_min=180)
    # If the dashboard is reachable the process is running — don't show offline
    # just because there was no recent trading (e.g. weekend/holiday idle).
    if status == "offline" and _is_dashboard_up():
        status = "stale"
    health = Health(status=status, last_seen_utc=last_ts, minutes_since=mins)

    latest_eq = conn.execute(
        "SELECT equity FROM account_equity_history ORDER BY ts_utc DESC LIMIT 1"
    ).fetchone()
    open_trades = conn.execute(
        "SELECT COUNT(*) AS n FROM trades WHERE closed_utc IS NULL"
    ).fetchone()["n"]
    closed_trades = conn.execute(
        "SELECT COUNT(*) AS n FROM trades WHERE closed_utc IS NOT NULL"
    ).fetchone()["n"]
    hour_ago = (datetime.utcnow() - timedelta(hours=1)).isoformat()
    decisions_1h = conn.execute(
        "SELECT COUNT(*) AS n FROM decisions WHERE ts_utc >= ?", (hour_ago,)
    ).fetchone()["n"]

    kpis = [
        KPI("Equity", f"${latest_eq['equity']:,.2f}" if latest_eq else "—",
            raw=float(latest_eq["equity"]) if latest_eq else None),
        KPI("Open Trades", str(open_trades), raw=float(open_trades)),
        KPI("Closed Trades", str(closed_trades), raw=float(closed_trades)),
        KPI("Decisions / 1h", str(decisions_1h), raw=float(decisions_1h)),
    ]

    activity = [
        ActivityRow(
            ts_utc=_parse_iso(r["ts_utc"]),
            symbol=r["symbol"],
            action=r["action"],
            detail=f"{r['regime']} → {r['strategy_considered']}: {r['reason']}",
        )
        for r in conn.execute(
            "SELECT ts_utc, symbol, regime, strategy_considered, action, reason "
            "FROM decisions ORDER BY ts_utc DESC LIMIT 12"
        )
    ]

    equity_curve = [
        EquityPoint(ts_utc=_parse_iso(r["ts_utc"]), equity=float(r["equity"]))
        for r in conn.execute(
            "SELECT ts_utc, equity FROM account_equity_history ORDER BY ts_utc ASC LIMIT 500"
        )
    ]

    return AgentSnapshot(health=health, kpis=kpis, recent_activity=activity, equity_curve=equity_curve)


def _last_decision_ts(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT MAX(ts_utc) AS ts FROM decisions").fetchone()
    return _parse_iso(row["ts"]) if row and row["ts"] else None


def _parse_iso(s: str) -> datetime:
    # options_bot writes ISO with +00:00; strip the suffix for naive comparison.
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
