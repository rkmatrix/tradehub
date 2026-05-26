"""Adapter: ai_trade_bot. No SQLite — pulls everything from the project's
Flask dashboard JSON API on :5051."""
from __future__ import annotations

import json
from datetime import datetime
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


DASH_URL = "http://127.0.0.1:5051"
TIMEOUT = 1.5


class AITradeBotAgent:
    id = "ai_trade_bot"
    name = "AI Trade Bot"
    accent = "#4dd0e1"
    logo = "AI"
    description = (
        "RL-driven multi-strategy live cockpit (Phase 26+). Real-time signals, equity, positions."
    )
    native_url = DASH_URL

    def snapshot(self) -> AgentSnapshot:
        bot_status = _get_json("/api/bot/status")
        if bot_status is None:
            return AgentSnapshot(
                health=Health(status="offline", error="dashboard unreachable on :5051"),
                notes=["Bot dashboard not responding. Start it via start_tradehub.ps1."],
            )

        last_activity = _parse_loose(bot_status.get("last_activity"))
        status, mins = classify_freshness(last_activity, live_within_min=10, stale_within_min=120)
        if not bot_status.get("alive", True):
            status = "offline"
        elif status == "offline":
            # Process is running and alive — weekend/holiday idle, not truly offline.
            status = "stale"
        health = Health(status=status, last_seen_utc=last_activity, minutes_since=mins)

        metrics = _get_json("/api/metrics/current") or {}
        kpis: list[KPI] = []
        equity = _safe_float(metrics.get("equity"))
        daily_pnl = _safe_float(metrics.get("daily_pnl"))
        daily_pnl_pct = _safe_float(metrics.get("daily_pnl_pct"))
        max_dd = _safe_float(metrics.get("max_drawdown"))
        buying_power = _safe_float(metrics.get("buying_power"))

        kpis.append(KPI("Equity", f"${equity:,.2f}" if equity is not None else "—", raw=equity))
        if daily_pnl is not None:
            kpis.append(KPI(
                "Day P&L", f"${daily_pnl:+,.2f}",
                delta_label=(f"{daily_pnl_pct:+.2%}" if daily_pnl_pct is not None else None),
                delta_positive=(daily_pnl > 0), raw=daily_pnl,
            ))
        if buying_power is not None:
            kpis.append(KPI("Buying Power", f"${buying_power:,.2f}", raw=buying_power))
        if max_dd is not None:
            kpis.append(KPI("Max Drawdown", f"{max_dd:.2%}", raw=max_dd))

        # Recent activity: today's Alpaca orders if available, else the last log line.
        activity: list[ActivityRow] = []
        trades = _get_json("/api/trades") or {}
        for t in (trades.get("trades") or trades.get("orders") or [])[:12]:
            ts = _parse_loose(t.get("submitted_at") or t.get("created_at") or t.get("ts"))
            if ts is None:
                continue
            activity.append(ActivityRow(
                ts_utc=ts,
                symbol=str(t.get("symbol") or "?"),
                action=str(t.get("side") or t.get("status") or "order"),
                detail=f"{t.get('qty', '?')}@{t.get('filled_avg_price') or t.get('limit_price') or '?'} "
                       f"[{t.get('status', '')}]",
            ))
        if not activity and bot_status.get("last_log_line"):
            activity.append(ActivityRow(
                ts_utc=last_activity or datetime.utcnow(),
                symbol="—",
                action="log",
                detail=str(bot_status["last_log_line"])[:200],
            ))

        # Equity curve from /api/metrics/equity-curve?hours=24 if present.
        equity_curve: list[EquityPoint] = []
        eq = _get_json("/api/metrics/equity-curve?hours=24") or {}
        for pt in (eq.get("points") or eq.get("data") or []):
            ts = _parse_loose(pt.get("ts") or pt.get("timestamp"))
            v = _safe_float(pt.get("equity") or pt.get("value"))
            if ts is not None and v is not None:
                equity_curve.append(EquityPoint(ts_utc=ts, equity=v))

        notes: list[str] = []
        if bot_status.get("kill_switch_active"):
            notes.append("⚠ Kill switch active — bot is halted.")
        return AgentSnapshot(
            health=health, kpis=kpis, recent_activity=activity,
            equity_curve=equity_curve, notes=notes,
        )


def _get_json(path: str) -> dict | None:
    try:
        with urlopen(f"{DASH_URL}{path}", timeout=TIMEOUT) as r:
            return json.loads(r.read().decode())
    except (URLError, TimeoutError, OSError, ValueError):
        return None


def _safe_float(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _parse_loose(s) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None
