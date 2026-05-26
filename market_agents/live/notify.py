"""Telegram notifications. Reads TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID from env.
If either is missing, silently no-ops (so the system works fine without Telegram set up).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import requests

logger = logging.getLogger(__name__)
ENV_PATH = Path(__file__).parent.parent / ".env"

# .env is loaded by broker.py; we also load here in case notify is imported standalone.
if ENV_PATH.exists():
    for line in ENV_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN")) and bool(os.environ.get("TELEGRAM_CHAT_ID"))


def send(text: str, parse_mode: str = "Markdown") -> bool:
    """Send a Telegram message. Returns True if delivered, False otherwise."""
    if not _telegram_configured():
        logger.info("Telegram not configured; would have sent: %s", text)
        return False
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        r = requests.post(url, json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }, timeout=10)
        ok = r.status_code == 200 and r.json().get("ok", False)
        if not ok:
            logger.warning("Telegram send failed: %s %s", r.status_code, r.text[:200])
        return ok
    except Exception as e:
        logger.warning("Telegram send error: %s", e)
        return False


def notify_fill(agent: str, symbol: str, side: str, filled_qty: float,
                avg_price: float, status: str, extra: str = "") -> None:
    emoji = "✅" if "FILLED" in status.upper() else "⚠️"
    side_clean = side.replace("OrderSide.", "")
    msg = (
        f"{emoji} *{agent}* fill\n"
        f"`{side_clean}` *{filled_qty:g}* {symbol} @ `${avg_price:,.4f}`\n"
        f"status: `{status}`"
    )
    if extra:
        msg += f"\n{extra}"
    send(msg)


def notify_halt(agent: str, reason: str) -> None:
    send(f"🛑 *{agent}* HALTED\n{reason}")


def notify_signal(agent: str, symbol: str, action: str, reason: str) -> None:
    """Optional — only used for the Wheel weekly signal so user knows it ran."""
    send(f"📊 *{agent}* signal on {symbol}\n`{action}` — {reason}")
