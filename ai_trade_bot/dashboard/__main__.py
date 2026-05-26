"""
Dashboard entry point for running as module:  python -m dashboard
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Add parent directory to path
dashboard_dir = Path(__file__).parent
parent_dir = dashboard_dir.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

# Run from project root so relative paths resolve
os.chdir(parent_dir)

from dashboard.app import app, socketio  # noqa: E402

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5050))
    debug_mode = os.getenv("FLASK_ENV", "production").lower() == "development"
    socketio.run(app, debug=debug_mode, host="0.0.0.0", port=port, use_reloader=False)
