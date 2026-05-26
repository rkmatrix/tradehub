"""Agent protocol — the contract each project adapter implements.

The shell only ever talks to projects through this interface. Adapters are
allowed to read project DB files directly (pure sqlite3) and probe project HTTP
endpoints, but they must never import project code. Each project's runtime deps
stay isolated.

Each adapter returns one AgentSnapshot per render. Snapshots are cheap to build
(< ~200ms target); if data is missing or unreachable, return a degraded
snapshot with health.status set to 'offline'/'no_data' rather than raising.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass
class Health:
    """Liveness signal for one agent."""
    status: str                                # 'live' | 'stale' | 'offline' | 'no_data' | 'unknown'
    last_seen_utc: datetime | None = None
    minutes_since: float | None = None
    error: str | None = None


@dataclass
class KPI:
    """A single number to render on a tile or detail page."""
    label: str
    value: str                                  # pre-formatted display string
    raw: float | None = None                    # underlying number, for sorting/coloring
    delta_label: str | None = None              # e.g. "+1.24%", "-$340"
    delta_positive: bool | None = None          # True=green, False=red, None=neutral


@dataclass
class ActivityRow:
    """One row in the recent-activity list (decision/fill/signal/etc.)."""
    ts_utc: datetime
    symbol: str
    action: str                                 # 'enter' | 'exit' | 'skip' | 'fill' | 'signal' | ...
    detail: str                                 # one-line free text


@dataclass
class EquityPoint:
    ts_utc: datetime
    equity: float


@dataclass
class AgentSnapshot:
    """Everything the dashboard needs to render one agent."""
    health: Health
    kpis: list[KPI] = field(default_factory=list)
    recent_activity: list[ActivityRow] = field(default_factory=list)
    equity_curve: list[EquityPoint] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # adapter-side warnings to surface


class Agent(Protocol):
    """Contract every project adapter implements."""

    id: str                                         # stable url-safe slug
    name: str                                       # display name
    accent: str                                     # hex color
    logo: str                                       # 2-char monogram
    description: str
    native_url: str                                 # link to project's own dashboard

    def snapshot(self) -> AgentSnapshot: ...        # MUST NOT raise


# --- shared helpers ----------------------------------------------------------

def classify_freshness(
    last_seen_utc: datetime | None,
    *,
    live_within_min: float = 15.0,
    stale_within_min: float = 120.0,
) -> tuple[str, float | None]:
    """Map an age in minutes to a status string.

    'live' if seen within `live_within_min`, 'stale' if within `stale_within_min`,
    else 'offline'. Returns ('no_data', None) if last_seen_utc is None.
    """
    if last_seen_utc is None:
        return "no_data", None
    now = datetime.utcnow()
    # Strip tzinfo if present so subtraction works regardless of input.
    ls = last_seen_utc.replace(tzinfo=None) if last_seen_utc.tzinfo else last_seen_utc
    minutes = (now - ls).total_seconds() / 60.0
    if minutes < 0:
        minutes = 0.0
    if minutes <= live_within_min:
        return "live", minutes
    if minutes <= stale_within_min:
        return "stale", minutes
    return "offline", minutes
