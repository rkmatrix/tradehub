"""Shared in-memory state for the master agent monitor.

The poller thread writes; web requests read. A single Lock guards both.
History is bounded (deque) so memory stays flat across long uptimes.

Nothing here is persisted — on shell restart, history rebuilds from the first
poll. The event log is also volatile. If durability becomes important later,
swap MonitorState.add_* implementations to also write to a SQLite file.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Iterable


# 30s poll × 720 samples = 6 hours of history per agent.
HISTORY_LIMIT = 720
EVENT_LOG_LIMIT = 300


class Severity(str, Enum):
    INFO = "info"
    WARN = "warn"
    CRIT = "crit"


@dataclass(frozen=True)
class Concern:
    """A live problem the monitor has identified. Same (agent_id, kind) won't re-alert."""
    agent_id: str
    kind: str                              # e.g. 'offline', 'no_activity', 'equity_drop', 'adapter_error'
    severity: Severity
    message: str


@dataclass
class Event:
    """One entry in the audit log — a state transition the monitor saw."""
    ts_utc: datetime
    agent_id: str
    kind: str                              # mirrors Concern.kind plus 'resolved'
    severity: Severity
    message: str
    transition: str                        # 'opened' | 'resolved'


@dataclass
class HistorySample:
    """One snapshot row kept per poll cycle for trend analysis."""
    ts_utc: datetime
    status: str                            # health.status string
    last_seen_utc: datetime | None
    equity: float | None                   # whichever KPI is treated as 'Equity', if any
    activity_count: int                    # len(recent_activity) at poll time
    error: str | None


class MonitorState:
    """Thread-safe store for poller history + active concerns + event log.

    Read methods return defensive copies so callers can iterate without the lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, deque[HistorySample]] = {}
        self._active: dict[tuple[str, str], Concern] = {}
        self._events: deque[Event] = deque(maxlen=EVENT_LOG_LIMIT)
        self._last_poll_ts: datetime | None = None
        self._poll_count: int = 0
        self._poll_errors: int = 0
        self._notifier_status: str = "disabled"   # set by notifier on startup

    # ---- writes (poller thread only) ----

    def append_sample(self, agent_id: str, sample: HistorySample) -> None:
        with self._lock:
            dq = self._history.setdefault(agent_id, deque(maxlen=HISTORY_LIMIT))
            dq.append(sample)

    def reconcile_concerns(self, current: Iterable[Concern]) -> tuple[list[Concern], list[Concern]]:
        """Diff `current` against last-seen active set.

        Returns (newly_opened, newly_resolved) without notifying — caller (poller)
        does the notification so we can keep this module side-effect-free.
        """
        current_list = list(current)
        with self._lock:
            new_keys = {(c.agent_id, c.kind): c for c in current_list}
            old_keys = self._active
            opened = [c for k, c in new_keys.items() if k not in old_keys]
            resolved = [old_keys[k] for k in old_keys.keys() if k not in new_keys]
            self._active = new_keys
        return opened, resolved

    def log_event(self, ev: Event) -> None:
        with self._lock:
            self._events.appendleft(ev)

    def record_poll(self, ts: datetime, errored: bool) -> None:
        with self._lock:
            self._last_poll_ts = ts
            self._poll_count += 1
            if errored:
                self._poll_errors += 1

    def set_notifier_status(self, status: str) -> None:
        with self._lock:
            self._notifier_status = status

    # ---- reads (web requests) ----

    def snapshot_for_api(self) -> dict:
        with self._lock:
            return {
                "last_poll_utc": self._last_poll_ts.isoformat() if self._last_poll_ts else None,
                "poll_count": self._poll_count,
                "poll_errors": self._poll_errors,
                "notifier_status": self._notifier_status,
                "active_concerns": [_concern_to_dict(c) for c in self._active.values()],
                "events": [_event_to_dict(e) for e in self._events],
                "history": {
                    agent_id: [_sample_to_dict(s) for s in dq]
                    for agent_id, dq in self._history.items()
                },
            }

    def latest_sample(self, agent_id: str) -> HistorySample | None:
        with self._lock:
            dq = self._history.get(agent_id)
            return dq[-1] if dq else None

    def history_for(self, agent_id: str) -> list[HistorySample]:
        with self._lock:
            return list(self._history.get(agent_id, ()))


def _concern_to_dict(c: Concern) -> dict:
    return {"agent_id": c.agent_id, "kind": c.kind, "severity": c.severity.value, "message": c.message}


def _event_to_dict(e: Event) -> dict:
    return {
        "ts_utc": e.ts_utc.isoformat(),
        "agent_id": e.agent_id,
        "kind": e.kind,
        "severity": e.severity.value,
        "message": e.message,
        "transition": e.transition,
    }


def _sample_to_dict(s: HistorySample) -> dict:
    return {
        "ts_utc": s.ts_utc.isoformat(),
        "status": s.status,
        "last_seen_utc": s.last_seen_utc.isoformat() if s.last_seen_utc else None,
        "equity": s.equity,
        "activity_count": s.activity_count,
        "error": s.error,
    }


# Process-wide singleton. Imported by poller (write) and Flask (read).
MONITOR = MonitorState()
