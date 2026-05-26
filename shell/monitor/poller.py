"""Background poller — the heart of the master agent.

Spawns one daemon thread on `start_poller()`. The thread:
  1. Snapshots every registered agent.
  2. Stores a HistorySample per agent.
  3. Runs detectors → reconciles against active concerns.
  4. Calls notifier on the diff (opened / resolved).

If snapshot() throws (shouldn't, but guard anyway), the agent's sample is
recorded with status='offline' and error set. The thread itself never dies on
exceptions — that would silently disable monitoring.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from shell.agents import REGISTRY
from shell.agents.base import AgentSnapshot, Health
from shell.monitor.detectors import extract_equity, run_all
from shell.monitor.notifier import init_notifier, notify_opened, notify_resolved
from shell.monitor.state import MONITOR, HistorySample


POLL_INTERVAL_SECONDS = 30.0

log = logging.getLogger("tradehub.monitor")


_thread: threading.Thread | None = None
_stop = threading.Event()


def start_poller() -> None:
    """Start the daemon thread. Idempotent — safe to call multiple times."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    init_notifier()
    _stop.clear()
    _thread = threading.Thread(target=_run_loop, name="tradehub-monitor", daemon=True)
    _thread.start()
    log.info("monitor poller started (interval=%ss)", POLL_INTERVAL_SECONDS)


def stop_poller() -> None:
    """Signal the loop to exit. Mostly useful in tests."""
    _stop.set()


def poll_once() -> None:
    """Run a single poll cycle synchronously. Exposed for tests + the manager 'refresh' button."""
    _cycle()


# ─── Internals ─────────────────────────────────────────────────────────────────

def _run_loop() -> None:
    # First cycle immediately so the Manager page has data the moment it loads.
    _cycle()
    while not _stop.wait(POLL_INTERVAL_SECONDS):
        try:
            _cycle()
        except Exception:                  # noqa: BLE001
            log.exception("poll cycle failed unexpectedly — continuing")


def _cycle() -> None:
    ts = datetime.utcnow()
    errored = False
    current_concerns = []

    for agent in REGISTRY:
        try:
            snap = agent.snapshot()
        except Exception as e:              # noqa: BLE001 — adapter contract says it shouldn't raise, but defend
            log.exception("snapshot raised for %s", agent.id)
            errored = True
            snap = AgentSnapshot(health=Health(status="offline", error=f"adapter raised: {e!r}"))

        MONITOR.append_sample(agent.id, _to_sample(ts, snap))
        hist = MONITOR.history_for(agent.id)
        current_concerns.extend(run_all(agent.id, snap, hist))

    opened, resolved = MONITOR.reconcile_concerns(current_concerns)
    for c in opened:
        notify_opened(c)
    for c in resolved:
        notify_resolved(c)
    MONITOR.record_poll(ts, errored)


def _to_sample(ts: datetime, snap: AgentSnapshot) -> HistorySample:
    return HistorySample(
        ts_utc=ts,
        status=snap.health.status,
        last_seen_utc=snap.health.last_seen_utc,
        equity=extract_equity(snap),
        activity_count=len(snap.recent_activity),
        error=snap.health.error,
    )
