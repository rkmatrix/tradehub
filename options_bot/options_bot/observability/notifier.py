"""Optional Telegram/Discord notifications on entries, exits, and risk breaches.

Disabled when credentials aren't set. Failures don't propagate to the engine —
notifications are nice-to-have, not safety-critical (the SQLite log is the source of truth).
"""

from __future__ import annotations

import httpx

from options_bot.observability.logger import get_logger
from options_bot.settings import Settings

log = get_logger(__name__)


class Notifier:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=5.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def notify(self, message: str) -> None:
        await self._maybe_telegram(message)
        await self._maybe_discord(message)

    async def _maybe_telegram(self, message: str) -> None:
        if not self._settings.telegram_bot_token or not self._settings.telegram_chat_id:
            return
        url = f"https://api.telegram.org/bot{self._settings.telegram_bot_token}/sendMessage"
        try:
            await self._client.post(url, json={"chat_id": self._settings.telegram_chat_id, "text": message})
        except Exception as e:
            log.warning("telegram_notify_failed", error=str(e))

    async def _maybe_discord(self, message: str) -> None:
        if not self._settings.discord_webhook_url:
            return
        try:
            await self._client.post(self._settings.discord_webhook_url, json={"content": message})
        except Exception as e:
            log.warning("discord_notify_failed", error=str(e))
