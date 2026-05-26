"""Anomaly detectors.

Each detector function takes a (snapshot, history) pair for one agent and
returns 0+ Concern objects. The poller calls all detectors per agent, unions
the results, and reconciles against the previous active set.

Detectors must be pure (no IO, no side effects). Adding a new one means writing
one function and appending it to DETECTORS at the bottom.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Iterable

from shell.agents.base import AgentSnapshot
from shell.monitor.state import Concern, HistorySample, Severity


# Each agent gets an expected "activity window" — how stale before we worry.
# Continuous bots: tight window. Scheduled bots: very loose. Research tools: loose.
EXPECTED_ACTIVITY_MIN: dict[str, float] = {
    "ai_trade_bot":   30.0,
    "options_bot":    30.0,
    "market_agents":  60 * 36.0,           # daily scheduled — concern at 36h silence
    "strategy_lab":   60 * 48.0,           # user-driven — concern at 48h silence
}
EXPECTED_ACTIVITY_DEFAULT_MIN = 60.0

# Equity-drop detector: warn if equity dropped more than this % from peak in window.
EQUITY_DROP_THRESHOLD_PCT = 0.03           # 3%
EQUITY_DROP_WINDOW_MIN = 60.0


# ─── Detectors ─────────────────────────────────────────────────────────────────

def detect_offline(agent_id: str, snap: AgentSnapshot, _hist: list[HistorySample]) -> list[Concern]:
    """Health says we can't see the agent at all."""
    if snap.health.status == "offline":
        msg = f"{agent_id} is offline"
        if snap.health.minutes_since is not None:
            msg += f" (last seen {snap.health.minutes_since:.0f}m ago)"
        if snap.health.error:
            msg += f" — {snap.health.error[:120]}"
        return [Concern(agent_id, "offline", Severity.CRIT, msg)]
    return []


def detect_no_activity(agent_id: str, snap: AgentSnapshot, _hist: list[HistorySample]) -> list[Concern]:
    """Agent's last activity is older than its expected cadence window."""
    expected = EXPECTED_ACTIVITY_MIN.get(agent_id, EXPECTED_ACTIVITY_DEFAULT_MIN)
    mins = snap.health.minutes_since
    if mins is None or snap.health.status == "offline":
        return []                          # offline detector already covers this
    if mins > expected:
        return [Concern(
            agent_id, "no_activity", Severity.WARN,
            f"{agent_id} has not posted activity in {mins:.0f} minutes (expected within {expected:.0f}m)",
        )]
    return []


def detect_adapter_error(agent_id: str, snap: AgentSnapshot, _hist: list[HistorySample]) -> list[Concern]:
    """Adapter caught an exception and surfaced it on health.error."""
    if snap.health.error and snap.health.status not in ("offline",):
        return [Concern(
            agent_id, "adapter_error", Severity.WARN,
            f"{agent_id} adapter error: {snap.health.error[:200]}",
        )]
    return []


def detect_equity_drop(agent_id: str, snap: AgentSnapshot, hist: list[HistorySample]) -> list[Concern]:
    """Equity dropped > EQUITY_DROP_THRESHOLD_PCT from peak inside the window."""
    if not hist:
        return []
    latest_equity = _latest_equity_from_snapshot(snap)
    if latest_equity is None or latest_equity <= 0:
        return []
    cutoff = datetime.utcnow() - timedelta(minutes=EQUITY_DROP_WINDOW_MIN)
    window = [s.equity for s in hist if s.ts_utc >= cutoff and s.equity is not None and s.equity > 0]
    if len(window) < 2:
        return []
    peak = max(window)
    drop_pct = (peak - latest_equity) / peak
    if drop_pct >= EQUITY_DROP_THRESHOLD_PCT:
        return [Concern(
            agent_id, "equity_drop", Severity.CRIT,
            f"{agent_id} equity dropped {drop_pct:.2%} from ${peak:,.2f} to ${latest_equity:,.2f} "
            f"in the last {EQUITY_DROP_WINDOW_MIN:.0f}m",
        )]
    return []


DETECTORS: list[Callable[[str, AgentSnapshot, list[HistorySample]], list[Concern]]] = [
    detect_offline,
    detect_no_activity,
    detect_adapter_error,
    detect_equity_drop,
]


# ─── Helpers ───────────────────────────────────────────────────────────────────

def run_all(agent_id: str, snap: AgentSnapshot, hist: list[HistorySample]) -> Iterable[Concern]:
    for fn in DETECTORS:
        yield from fn(agent_id, snap, hist)


def _latest_equity_from_snapshot(snap: AgentSnapshot) -> float | None:
    """Find the first KPI labeled like equity. Adapters all label theirs starting with 'Equity'."""
    for k in snap.kpis:
        if k.label.lower().startswith("equity") and k.raw is not None:
            return float(k.raw)
    return None


# Re-exported so the poller can build HistorySample without duplicating logic.
extract_equity = _latest_equity_from_snapshot
