"""Notifier — fans concern transitions out to Telegram and the in-memory event log.

Telegram is opt-in: enabled when TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID env vars
are set. If they aren't, alerts still appear on the Manager page — Telegram is
purely a push channel on top.

Read order for credentials:
  1. TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID env vars
  2. SHELL_TELEGRAM_BOT_TOKEN / SHELL_TELEGRAM_CHAT_ID (shell-scoped overrides)

Notifications are deduped at the source: the poller only calls us on transition
(opened/resolved), so we never re-spam during a persistent concern.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from urllib.error import URLError
from urllib.request import Request, urlopen

from shell.monitor.state import MONITOR, Concern, Event, Severity


_TELEGRAM_TIMEOUT = 3.0


def _telegram_creds() -> tuple[str, str] | None:
    token = os.getenv("SHELL_TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("SHELL_TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        return token, chat
    return None


def init_notifier() -> None:
    """Stamp the notifier status string for the Manager page footer."""
    creds = _telegram_creds()
    if creds:
        masked = creds[0][:6] + "…" + creds[0][-4:]
        MONITOR.set_notifier_status(f"telegram:on bot={masked} chat={creds[1]}")
    else:
        MONITOR.set_notifier_status("telegram:off (set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID to enable)")


def notify_opened(c: Concern) -> None:
    _emit(c.agent_id, c.kind, c.severity, c.message, "opened")


def notify_resolved(c: Concern) -> None:
    _emit(c.agent_id, "resolved", Severity.INFO, f"{c.kind}: {c.message}", "resolved")


def notify_custom(agent_id: str, kind: str, severity: Severity, message: str) -> None:
    """Used by the manual test-alert endpoint."""
    _emit(agent_id, kind, severity, message, "opened")


# ─── Internals ─────────────────────────────────────────────────────────────────

def _emit(agent_id: str, kind: str, severity: Severity, message: str, transition: str) -> None:
    ev = Event(
        ts_utc=datetime.utcnow(),
        agent_id=agent_id, kind=kind, severity=severity,
        message=message, transition=transition,
    )
    MONITOR.log_event(ev)
    creds = _telegram_creds()
    if creds is None:
        return
    # Telegram I/O on a thread so a slow API doesn't stall the poller loop.
    threading.Thread(target=_send_telegram, args=(creds, ev), daemon=True).start()


def _send_telegram(creds: tuple[str, str], ev: Event) -> None:
    token, chat = creds
    icon = {"opened": {"crit": "🔴", "warn": "🟡", "info": "🔵"}[ev.severity.value],
            "resolved": "🟢"}[ev.transition]
    text = (f"{icon} *TradeHub* — `{ev.agent_id}` *{ev.transition}*\n"
            f"_{ev.kind}_: {ev.message}")
    payload = json.dumps({
        "chat_id": chat,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }).encode()
    req = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=_TELEGRAM_TIMEOUT) as r:
            r.read()
    except (URLError, TimeoutError, OSError):
        # Don't crash the poller over a Telegram outage. Event is already logged.
        pass
