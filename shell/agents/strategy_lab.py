"""Adapter: strategy_lab. No DB — reads reports/health.json and run_ledger.jsonl from disk.

Strategy Lab is a research tool, not a live trader, so the snapshot semantics
are slightly different: 'live' = recently active (someone is running backtests),
'stale' = idle for hours, 'offline' = no signs of activity at all.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from shell.agents.base import (
    ActivityRow,
    AgentSnapshot,
    EquityPoint,
    Health,
    KPI,
    classify_freshness,
)


TRADEHUB_ROOT = Path(__file__).resolve().parent.parent.parent
STRATEGY_DIR = TRADEHUB_ROOT / "strategy"
HEALTH_FILE = STRATEGY_DIR / "reports" / "health.json"
LEDGER_FILE = STRATEGY_DIR / "run_ledger.jsonl"
REPORTS_DIR = STRATEGY_DIR / "reports"


class StrategyLabAgent:
    id = "strategy_lab"
    name = "Strategy Lab"
    accent = "#f59e0b"
    logo = "SL"
    description = (
        "Walk-forward backtester + eligibility gate. Interactive research tool, not a live trader."
    )
    native_url = "http://127.0.0.1:5053"

    def snapshot(self) -> AgentSnapshot:
        if not STRATEGY_DIR.exists():
            return AgentSnapshot(
                health=Health(status="no_data", error=f"{STRATEGY_DIR} missing"),
            )

        # Health = freshness of health.json (Streamlit dashboard writes on render).
        last_seen = _read_health_timestamp()
        # Strategy Lab gets a generous window — it's user-driven, not continuous.
        status, mins = classify_freshness(last_seen, live_within_min=30, stale_within_min=24 * 60)
        # If the Streamlit process is reachable, it's running — not truly offline.
        if status == "offline" and _is_dashboard_up():
            status = "stale"
        health = Health(status=status, last_seen_utc=last_seen, minutes_since=mins)

        # KPIs: total runs in ledger, reports on disk, last activity.
        runs_total, family_counts, last_run = _scan_ledger()
        reports_count = _count_reports()
        last_run_str = last_run.strftime("%Y-%m-%d %H:%M") if last_run else "—"

        kpis = [
            KPI("Walk-forward runs", str(runs_total), raw=float(runs_total)),
            KPI("Report artifacts", str(reports_count), raw=float(reports_count)),
            KPI("Strategy families", str(len(family_counts)), raw=float(len(family_counts))),
            KPI("Last run", last_run_str),
        ]

        # Recent activity: last 12 ledger entries.
        activity = _recent_ledger_rows(limit=12)

        return AgentSnapshot(
            health=health, kpis=kpis, recent_activity=activity, equity_curve=[],
            notes=[] if last_seen else ["health.json not yet written — open the native "
                                        "dashboard once to bootstrap."],
        )


def _is_dashboard_up() -> bool:
    """Return True if the Streamlit dashboard on :5053 is reachable."""
    try:
        from urllib.request import urlopen
        urlopen("http://127.0.0.1:5053", timeout=1.5)
        return True
    except Exception:
        return False


def _read_health_timestamp() -> datetime | None:
    if not HEALTH_FILE.exists():
        return None
    try:
        data = json.loads(HEALTH_FILE.read_text(encoding="utf-8"))
        ts = data.get("timestamp_utc")
        if ts:
            return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).replace(tzinfo=None)
    except (json.JSONDecodeError, ValueError, OSError):
        pass
    return None


def _scan_ledger() -> tuple[int, Counter, datetime | None]:
    if not LEDGER_FILE.exists():
        return 0, Counter(), None
    total = 0
    families: Counter = Counter()
    last_ts: datetime | None = None
    try:
        with LEDGER_FILE.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                total += 1
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                fam = rec.get("family_id") or rec.get("strategy_class")
                if fam:
                    families[fam] += 1
                ts_str = rec.get("timestamp")
                if ts_str:
                    try:
                        ts = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00")).replace(tzinfo=None)
                        if last_ts is None or ts > last_ts:
                            last_ts = ts
                    except ValueError:
                        pass
    except OSError:
        pass
    return total, families, last_ts


def _count_reports() -> int:
    if not REPORTS_DIR.exists():
        return 0
    try:
        return sum(1 for _ in REPORTS_DIR.iterdir() if _.is_file())
    except OSError:
        return 0


def _recent_ledger_rows(limit: int) -> list[ActivityRow]:
    if not LEDGER_FILE.exists():
        return []
    # Read all lines, take last N. Ledger files are usually small enough to slurp.
    try:
        lines = LEDGER_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[ActivityRow] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts_str = rec.get("timestamp")
        if not ts_str:
            continue
        try:
            ts = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            continue
        fam = rec.get("family_id") or rec.get("strategy_class", "?")
        mode = rec.get("mode", "?")
        fold = rec.get("fold_index")
        sweep = rec.get("sweep_id", "")[:24]
        detail = f"[{mode}] fold {fold} of sweep {sweep}" if fold is not None else f"[{mode}] {sweep}"
        out.append(ActivityRow(ts_utc=ts, symbol=str(fam)[:24], action=mode, detail=detail))
        if len(out) >= limit:
            break
    return out
