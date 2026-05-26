"""Entrypoint. Wires settings → broker → engine and starts the async scheduler.

Run with: `python -m options_bot.main` (after pip install -e .)
The engine itself lives in options_bot.engine.scheduler; this file is the boot path.
"""

from __future__ import annotations

import asyncio

from options_bot.observability.logger import configure_logging, get_logger
from options_bot.persistence.db import init_db
from options_bot.settings import get_settings, load_config


async def _run() -> None:
    settings = get_settings()  # raises LiveTradingBlockedError if TRADING_MODE != paper
    configure_logging(settings.log_level)
    log = get_logger(__name__)
    log.info("startup", trading_mode=settings.trading_mode, db_path=settings.db_path)

    init_db(settings.db_path)
    config = load_config()
    log.info("config_loaded", universe=config.get("universe"), strategies=list(config.get("strategies", {}).keys()))

    # Defer engine import so a misconfigured environment fails before pulling in
    # alpaca-py (which can be slow to import and noisy under bad credentials).
    from options_bot.engine.scheduler import Scheduler

    scheduler = Scheduler.from_config(settings=settings, config=config)
    await scheduler.run_forever()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
