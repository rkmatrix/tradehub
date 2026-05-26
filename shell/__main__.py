"""TradeHub shell — landing page at http://127.0.0.1:5050 with menu items
linking out to each project's own dashboard.

Run with: python -m shell  (from TradeHub root)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shell.app import app  # noqa: E402


def main():
    port = int(os.getenv("SHELL_PORT", os.getenv("PORT", 5050)))
    host = os.getenv("HOST", "127.0.0.1")
    debug = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
