"""Environment + config loading with the paper-only hard constraint.

The constraint isn't a feature flag — it's structural. We raise at import-time if
TRADING_MODE != "paper" so that *no* downstream code can route to a live endpoint
even by accident. Tests inject a fake settings object; they don't bypass this guard.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LiveTradingBlockedError(RuntimeError):
    """Raised when anything tries to enable live trading. Never catch this."""


class Settings(BaseSettings):
    """Process-level settings. Loaded once at startup, immutable afterwards."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Hard constraint
    trading_mode: str = Field(default="paper", description="Must be 'paper'. Any other value aborts.")

    # Alpaca paper
    alpaca_api_key: str = ""
    alpaca_api_secret: str = ""
    alpaca_paper_base_url: str = "https://paper-api.alpaca.markets"
    alpaca_data_base_url: str = "https://data.alpaca.markets"

    # External data
    finnhub_api_key: str = ""
    fred_api_key: str = ""
    risk_free_rate_fallback: float = 0.045

    # Notifications
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    discord_webhook_url: str = ""

    # Runtime
    log_level: str = "INFO"
    db_path: str = "./data/options_bot.db"
    config_path: str = "./config.yaml"

    @field_validator("trading_mode")
    @classmethod
    def _enforce_paper_only(cls, v: str) -> str:
        # The whole project's safety story rests on this check. Don't loosen it.
        if v.strip().lower() != "paper":
            raise LiveTradingBlockedError(
                f"TRADING_MODE='{v}' is not allowed in this project phase. "
                f"Only TRADING_MODE=paper is permitted. "
                f"Live trading is structurally disabled."
            )
        return "paper"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load config.yaml. Pure read; we do not write to this file at runtime."""
    p = Path(path) if path else Path(get_settings().config_path)
    if not p.exists():
        raise FileNotFoundError(f"config not found at {p}")
    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"config at {p} did not parse to a mapping")
    return data


def assert_paper_only(endpoint: str) -> None:
    """Belt-and-braces guard for broker adapters. Reject anything not pointing at paper."""
    e = endpoint.lower()
    # Allowlist of paper endpoints. We grow this list, we never reach for a live host.
    paper_markers = ("paper-api.alpaca.markets", "data.alpaca.markets", "sandbox", "127.0.0.1", "localhost")
    if not any(m in e for m in paper_markers):
        raise LiveTradingBlockedError(
            f"Endpoint '{endpoint}' is not recognized as a paper/sandbox endpoint. Refusing to proceed."
        )
