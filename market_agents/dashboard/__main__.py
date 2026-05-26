"""Run with `python -m dashboard` from the market_agents/ directory.

Default port 5052 (TradeHub convention: shell=5050, ai_trade_bot=5051, market_agents=5052).
Override via PORT env var.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Ensure market_agents/ is on sys.path so `from live.*` resolves when invoked from
# anywhere (TradeHub root, scheduler, etc).
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.app import app  # noqa: E402


def main():
    port = int(os.getenv("PORT", 5052))
    host = os.getenv("HOST", "127.0.0.1")
    debug = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
