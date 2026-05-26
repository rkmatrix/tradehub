"""Adapter: market_agents. Reads paper_journal.db directly and the dashboard's
HTTP API for live Alpaca account snapshot (cached, so cheap when dashboard up)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from shell.agents.base import (
    ActivityRow,
    AgentSnapshot,
    EquityPoint,
    Health,
    KPI,
    classify_freshness,
)


TRADEHUB_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = TRADEHUB_ROOT / "market_agents" / "logs" / "paper_journal.db"
DASH_URL = "http://127.0.0.1:5052"


class MarketAgentsAgent:
    id = "market_agents"
    name = "Market Agents"
    accent = "#a78bfa"
    logo = "MA"
    description = (
        "Rule-based paper-trading agents (OvernightGap, RSI2, Wheel). "
        "Read-only journal over Alpaca."
    )
    native_url = DASH_URL

    def snapshot(self) -> AgentSnapshot:
        if not DB_PATH.exists():
            return AgentSnapshot(
                health=Health(status="no_data", error=f"DB not found at {DB_PATH}"),
                notes=["Journal will be created when scheduled tasks run."],
            )
        try:
            with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0) as conn:
                conn.row_factory = sqlite3.Row
                return _build_snapshot(conn)
        except Exception as e:
            return AgentSnapshot(health=Health(status="offline", error=str(e)))


def _build_snapshot(conn: sqlite3.Connection) -> AgentSnapshot:
    last_signal = _last_ts(conn, "signals")
    last_fill = _last_ts(conn, "fills")
    last_any = max(filter(None, [last_signal, last_fill]), default=None)
    # Scheduled agents only run at 8:35 / 14:55 CT — much wider freshness windows.
    status, mins = classify_freshness(last_any, live_within_min=24 * 60, stale_within_min=72 * 60)
    health = Health(status=status, last_seen_utc=last_any, minutes_since=mins)

    signals_total = conn.execute("SELECT COUNT(*) AS n FROM signals").fetchone()["n"]
    fills_total = conn.execute("SELECT COUNT(*) AS n FROM fills").fetchone()["n"]

    # Live equity from the dashboard's Alpaca-backed endpoint (cheap, cached upstream).
    live_equity = _fetch_live_equity()

    kpis: list[KPI] = [
        KPI("Equity (Alpaca)",
            f"${live_equity:,.2f}" if live_equity is not None else "—",
            raw=live_equity),
        KPI("Signals", str(signals_total), raw=float(signals_total)),
        KPI("Fills", str(fills_total), raw=float(fills_total)),
    ]

    # Recent activity = newest from signals ∪ fills.
    activity: list[ActivityRow] = []
    for r in conn.execute(
        "SELECT ts, agent, symbol, action, qty, price, reason FROM signals "
        "ORDER BY ts DESC LIMIT 8"
    ):
        detail = f"[{r['agent']}] {r['action']} {r['qty']}@{r['price']} — {r['reason'] or ''}".strip(" —")
        activity.append(ActivityRow(
            ts_utc=_parse_iso(r["ts"]), symbol=r["symbol"] or "?",
            action=r["action"] or "signal", detail=detail))
    for r in conn.execute(
        "SELECT ts, agent, symbol, side, filled_qty, avg_price, status FROM fills "
        "ORDER BY ts DESC LIMIT 8"
    ):
        detail = f"[{r['agent']}] FILL {r['side']} {r['filled_qty']}@{r['avg_price']} ({r['status']})"
        activity.append(ActivityRow(
            ts_utc=_parse_iso(r["ts"]), symbol=r["symbol"] or "?",
            action="fill", detail=detail))
    activity.sort(key=lambda a: a.ts_utc, reverse=True)
    activity = activity[:12]

    # Equity curve from snapshots: aggregate equity per timestamp across all agents.
    equity_curve = [
        EquityPoint(ts_utc=_parse_iso(r["ts"]), equity=float(r["equity"]))
        for r in conn.execute(
            "SELECT ts, SUM(equity) AS equity FROM snapshots "
            "GROUP BY ts ORDER BY ts ASC LIMIT 500"
        )
    ]

    return AgentSnapshot(health=health, kpis=kpis, recent_activity=activity, equity_curve=equity_curve)


def _last_ts(conn: sqlite3.Connection, table: str) -> datetime | None:
    row = conn.execute(f"SELECT MAX(ts) AS ts FROM {table}").fetchone()
    return _parse_iso(row["ts"]) if row and row["ts"] else None


def _fetch_live_equity() -> float | None:
    try:
        with urlopen(f"{DASH_URL}/api/account", timeout=1.5) as r:
            data = json.loads(r.read().decode())
        return float(data["equity"]) if data.get("ok") else None
    except (URLError, TimeoutError, OSError, KeyError, ValueError):
        return None


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
