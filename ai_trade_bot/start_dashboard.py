#!/usr/bin/env python3
"""
Compatibility entrypoint for Render.

Some Render services may still be configured to run:
  python start_dashboard.py

This shim delegates to the canonical Render-safe entrypoint:
  dashboard/app_render.py
"""

from __future__ import annotations

from pathlib import Path
import runpy


def main() -> None:
    repo_root = Path(__file__).resolve().parent
    target = repo_root / "dashboard" / "app_render.py"
    runpy.run_path(str(target), run_name="__main__")


if __name__ == "__main__":
    main()
