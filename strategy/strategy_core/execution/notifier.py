"""Telegram notification utility for Strategy Core.

Reads credentials from environment variables:
  TELEGRAM_BOT_TOKEN  — bot token from @BotFather
  TELEGRAM_CHAT_ID    — your personal chat ID

All functions are fire-and-forget: they log a warning on failure but never
raise, so a Telegram outage never crashes the trading loop.
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

log = logging.getLogger(__name__)

_TIMEOUT = 10  # seconds


def _token() -> str | None:
    return os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_TOKEN")


def _chat_id() -> str | None:
    return os.environ.get("TELEGRAM_CHAT_ID")


def _enabled() -> bool:
    return bool(
        os.environ.get("TELEGRAM_ENABLED", "").lower() in ("1", "true", "yes")
        and _token()
        and _chat_id()
    )


def send_message(text: str, *, parse_mode: str = "HTML") -> bool:
    """Send a Telegram message.  Returns True on success, False on any error."""
    if not _enabled():
        log.debug("Telegram disabled or credentials missing — skipping notification")
        return False
    url = f"https://api.telegram.org/bot{_token()}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": _chat_id(),
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=_TIMEOUT)
        resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Telegram send_message failed: %s", exc)
        return False


# ── High-level helpers ────────────────────────────────────────────────────────

_STRATEGY_LABELS: dict[str, str] = {
    "buy_and_hold_spy": "Buy & Hold S&P 500",
    "risk_parity_3a_voltarget": "Balanced Risk Portfolio",
    "risk_parity_3a": "Balanced Risk Portfolio",
}


def _strategy_label(name: str) -> str:
    return _STRATEGY_LABELS.get(name, name.replace("_", " ").title())


def _daily_status(drift_bps: float) -> str:
    if abs(drift_bps) < 5:
        return "on target ✓"
    elif abs(drift_bps) < 30:
        return "tiny gap from target (normal)"
    elif abs(drift_bps) < 100:
        return "small gap from target"
    else:
        return "notable gap from target — worth reviewing"


def notify_paper_tick(
    session_id: str,
    *,
    day: int,
    target: int,
    drift_bps: float,
    cumulative_bps: float,
    strategy: str,
    actual_equity: float | None = None,
    expected_equity: float | None = None,
) -> None:
    """Send a plain-English daily paper-tick summary."""
    label = _strategy_label(strategy)
    pct_done = int(day / target * 100)

    # Choose icon based on worst of daily or cumulative gap
    worst = max(abs(drift_bps), abs(cumulative_bps))
    icon = "✅" if worst < 30 else ("⚠️" if worst < 200 else "🚨")

    today_status = _daily_status(drift_bps)

    if actual_equity and expected_equity and expected_equity > 0:
        gap_usd = actual_equity - expected_equity
        gap_pct = (gap_usd / expected_equity) * 100
        money_line = (
            f"\nPortfolio value: <b>${actual_equity:,.0f}</b>  (target: ${expected_equity:,.0f})"
            f"\nOverall gap since start: <b>{gap_usd:+,.0f}</b> ({gap_pct:+.2f}%)"
        )
    else:
        cum_pct = cumulative_bps / 100
        money_line = f"\nTotal gap since start: <b>{cum_pct:+.2f}%</b>"

    text = (
        f"{icon} <b>Daily Update</b> — {session_id}\n"
        f"Strategy: {label}\n"
        f"Progress: Day {day} of {target} ({pct_done}% done)\n"
        f"Today: {today_status}"
        f"{money_line}"
    )
    send_message(text)


def notify_session_milestone(
    session_id: str,
    *,
    day: int,
    target: int,
    strategy: str,
    median_drift_bps: float,
) -> None:
    """Alert at key milestones: day 7, 14, 21, 28 (2-day warning), and completion."""
    label = _strategy_label(strategy)
    milestones = {
        7:  ("📅", "1-Week Update"),
        14: ("📅", "2-Week Update"),
        21: ("📅", "3-Week Update"),
        28: ("⏰", "2 Days Left — Time to Re-evaluate"),
        target: ("🎉", "Simulation Complete!"),
    }
    if day not in milestones:
        return
    icon, title = milestones[day]

    if median_drift_bps < 5:
        health = "Running perfectly — no detectable gap 👍"
    elif median_drift_bps < 30:
        health = f"Running normally — tiny typical daily gap ({median_drift_bps:.1f} bps = {median_drift_bps / 100:.2f}%)"
    elif median_drift_bps < 100:
        health = f"Small tracking gap on average ({median_drift_bps:.1f} bps/day = {median_drift_bps / 100:.2f}%) — acceptable"
    else:
        health = f"Notable tracking gap on average ({median_drift_bps:.1f} bps/day = {median_drift_bps / 100:.2f}%) — may need review"

    extra = ""
    if day == 28 or day == target:
        extra = (
            f"\n\nTo run a fresh evaluation:\n"
            f"<code>trade --mode evaluate --strategy {strategy} --start 2005-01-01 --end 2026-01-01</code>"
        )

    text = (
        f"{icon} <b>{title}</b>\n"
        f"Session: <code>{session_id}</code>  ·  {label}\n"
        f"Day {day} of {target}\n"
        f"{health}{extra}"
    )
    send_message(text)


def notify_error(session_id: str, error_type: str, message: str) -> None:
    """Send an error alert from the paper runner."""
    text = (
        f"🚨 <b>Paper runner error</b>\n"
        f"Session: <code>{session_id}</code>\n"
        f"Type: <code>{error_type}</code>\n"
        f"<pre>{message[:400]}</pre>"
    )
    send_message(text)


def notify_doctor_alert(check_name: str, detail: str) -> None:
    """Send an alert from the `trade --mode doctor` self-check."""
    text = (
        f"⚠️ <b>Doctor alert</b>: {check_name}\n"
        f"<pre>{detail[:400]}</pre>"
    )
    send_message(text)
