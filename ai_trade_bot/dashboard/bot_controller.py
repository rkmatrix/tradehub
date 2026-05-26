"""
Bot Controller — read-only-by-default introspection of the live trading bot.

The bot is started/stopped externally. This controller observes its process,
kill-switch flag, and log file. Start/stop endpoints are retained for
compatibility but only act if the user explicitly requests via the API.
"""
from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, date
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

from dashboard.log_parser import (
    count_ticks_today,
    extract_latest_regime,
    extract_latest_threshold,
    last_log_line,
    tail_log,
)

logger = logging.getLogger(__name__)


_BOT_SCRIPT_HINT = "phase26_realtime_live"


class BotController:
    """Inspect & lightly control the live trading bot."""

    def __init__(self) -> None:
        self.bot_script = Path("runner/phase26_realtime_live.py")
        self.kill_switch_path = Path("data/runtime/trading_disabled.flag")
        self.state_file = Path("data/runtime/bot_state.json")
        self.log_file = Path("data/logs/phase26_realtime_live.log")
        self._launched_process: Optional[subprocess.Popen] = None

    # ----- discovery -------------------------------------------------------

    def _find_bot_process(self) -> Optional[psutil.Process]:
        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                if not cmdline:
                    continue
                joined = " ".join(cmdline)
                if _BOT_SCRIPT_HINT in joined and "python" in (proc.info.get("name") or "").lower():
                    return proc
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    # ----- public API ------------------------------------------------------

    def get_status(self) -> Dict[str, Any]:
        proc = self._find_bot_process()
        alive = proc is not None
        kill_switch = self.kill_switch_path.exists()

        pid: Optional[int] = None
        uptime_sec: float = 0.0
        started_iso: Optional[str] = None
        if proc is not None:
            try:
                pid = proc.pid
                started_ts = proc.create_time()
                started_iso = datetime.fromtimestamp(started_ts).isoformat()
                uptime_sec = max(0.0, datetime.now().timestamp() - started_ts)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        last_line = last_log_line(self.log_file)
        last_tick_iso, last_tick_ts = self._last_tick(last_line)

        ticks_today = count_ticks_today(self.log_file)
        regime = extract_latest_regime(tail_log(self.log_file, n=200)) or {}

        return {
            # New canonical fields
            "alive": alive,
            "pid": pid,
            "uptime_sec": uptime_sec,
            "started_at": started_iso,
            "mode": self._detect_mode(),
            "kill_switch_active": kill_switch,
            "last_tick_iso": last_tick_iso,
            "last_tick_ts": last_tick_ts,
            "ticks_today": ticks_today,
            "last_log_line": last_line,
            "regime": regime,
            # Legacy compat fields kept so old JS still works.
            "status": "running" if alive else "stopped",
            "uptime_seconds": uptime_sec,
            "last_activity": last_tick_iso,
        }

    def start(self) -> Dict[str, Any]:
        if self._find_bot_process() is not None:
            return {"success": False, "message": "Bot already running"}
        try:
            self._launched_process = subprocess.Popen(
                ["python", str(self.bot_script)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._save_state({"status": "running", "started_at": datetime.now().isoformat()})
            return {"success": True, "message": "Bot started", "pid": self._launched_process.pid}
        except Exception as e:
            logger.exception("Failed to start bot")
            return {"success": False, "message": str(e)}

    def stop(self) -> Dict[str, Any]:
        proc = self._find_bot_process()
        if proc is None:
            return {"success": False, "message": "Bot not running"}
        try:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except psutil.TimeoutExpired:
                proc.kill()
            self._save_state({"status": "stopped", "stopped_at": datetime.now().isoformat()})
            return {"success": True, "message": "Bot stopped"}
        except Exception as e:
            logger.exception("Failed to stop bot")
            return {"success": False, "message": str(e)}

    def toggle_kill_switch(self, activate: bool) -> Dict[str, Any]:
        try:
            if activate:
                self.kill_switch_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "kill": True,
                    "enabled": True,
                    "status": "halted",
                    "activated_at": datetime.now().isoformat(),
                }
                self.kill_switch_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                return {"success": True, "message": "Kill switch activated", "active": True}
            else:
                if self.kill_switch_path.exists():
                    self.kill_switch_path.unlink()
                return {"success": True, "message": "Kill switch deactivated", "active": False}
        except Exception as e:
            logger.exception("Failed to toggle kill switch")
            return {"success": False, "message": str(e)}

    # ----- helpers ---------------------------------------------------------

    @staticmethod
    def _last_tick(line: Optional[str]) -> tuple[Optional[str], Optional[float]]:
        if not line:
            return None, None
        try:
            ts_str = line.split("|", 1)[0].strip()
            # e.g. "2026-01-26 11:24:44,556"
            ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S,%f")
            return ts.isoformat(), ts.timestamp()
        except Exception:
            return None, None

    def _detect_mode(self) -> str:
        # Cheap probe — read first few lines and look for MODE= or PAPER/LIVE words.
        try:
            with open(self.log_file, "r", encoding="utf-8", errors="ignore") as f:
                head = "".join([next(f) for _ in range(200)])
        except (FileNotFoundError, StopIteration, OSError):
            return "PAPER"
        upper = head.upper()
        if "MODE=LIVE" in upper or "MODE = LIVE" in upper:
            return "LIVE"
        if "MODE=PAPER" in upper or "MODE = PAPER" in upper:
            return "PAPER"
        if "PAPER" in upper:
            return "PAPER"
        return "UNKNOWN"

    def _save_state(self, state: Dict[str, Any]) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save bot state")
