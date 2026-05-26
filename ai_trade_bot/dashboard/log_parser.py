"""
Log parser for the live trading bot.

The bot writes to `data/logs/phase26_realtime_live.log`. This module exposes
helpers that tail the log efficiently (rolling read of just the last ~256 KB)
and parse out the structured signal, regime, equity, and skip-reason lines.
"""
from __future__ import annotations

import io
import os
import re
from collections import defaultdict, deque
from datetime import datetime, date, time as dtime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Regex catalog. Compiled once at import.
# ---------------------------------------------------------------------------

# Standard log line prefix: "2026-01-26 11:24:44,556 | INFO | Component | ..."
_LINE_PREFIX = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(?P<ms>\d+)\s*\|\s*"
    r"(?P<level>\w+)\s*\|\s*(?P<component>[^|]+?)\s*\|\s*(?P<msg>.*)$"
)

# Signals AAPL | price=297.23 | fused=0.0384 | ml=0.0384 | mom=0.0000 | agg=0.0000
_SIGNAL_RE = re.compile(
    r"Signals\s+(?P<symbol>[A-Z][A-Z0-9.\-]*)\s*\|\s*"
    r"price=(?P<price>-?\d+(?:\.\d+)?)\s*\|\s*"
    r"fused=(?P<fused>-?\d+(?:\.\d+)?)\s*\|\s*"
    r"ml=(?P<ml>-?\d+(?:\.\d+)?)\s*\|\s*"
    r"mom=(?P<mom>-?\d+(?:\.\d+)?)"
    r"(?:\s*\|\s*agg=(?P<agg>-?\d+(?:\.\d+)?))?"
)

# Equity: $116866.18  (leading whitespace possible)
_EQUITY_RE = re.compile(r"Equity:\s*\$?(?P<equity>-?\d+(?:\.\d+)?)")

# AggFactor=1.00 | Regime=neutral | DD=0.00% | Slope=0.000000
_REGIME_RE = re.compile(
    r"AggFactor=(?P<agg>-?\d+(?:\.\d+)?)\s*\|\s*"
    r"Regime=(?P<regime>\w+)\s*\|\s*"
    r"DD=(?P<dd>-?\d+(?:\.\d+)?)%\s*\|\s*"
    r"Slope=(?P<slope>-?\d+(?:\.\d+)?)"
)

# entry_threshold lines like "All candidate scores below entry_threshold 0.0450"
_ENTRY_THRESHOLD_RE = re.compile(r"entry_threshold\s+(?P<th>-?\d+(?:\.\d+)?)")

# Tick line marker. The bot logs many things per tick — we count a tick by the
# regime line because that fires once per cycle.
_TICK_MARKER_RE = re.compile(r"AggFactor=")


# ---------------------------------------------------------------------------
# Skip-reason canonicalisation.
# ---------------------------------------------------------------------------

_SKIP_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"All candidates filtered by Trade Quality Filter", re.I), "trade_quality_filter"),
    (re.compile(r"All candidate scores below entry_threshold", re.I), "below_entry_threshold"),
    (re.compile(r"spread_too_wide", re.I), "spread_too_wide"),
    (re.compile(r"kill[- ]switch", re.I), "kill_switch_active"),
    (re.compile(r"max[_ ]daily[_ ]loss", re.I), "max_daily_loss"),
    (re.compile(r"market\s+closed", re.I), "market_closed"),
    (re.compile(r"insufficient buying power", re.I), "insufficient_buying_power"),
    (re.compile(r"exposure\s+exceed", re.I), "exposure_exceeded"),
    (re.compile(r"cooldown", re.I), "cooldown"),
    (re.compile(r"correlation", re.I), "correlation_filter"),
    (re.compile(r"liquidity", re.I), "liquidity_filter"),
    (re.compile(r"low[_ ]volatility", re.I), "low_volatility"),
    (re.compile(r"position[_ ]limit", re.I), "position_limit"),
    (re.compile(r"max[_ ]positions", re.I), "max_positions"),
]


def _classify_skip(message: str) -> Optional[str]:
    """Return a canonical key for a skip-reason message, else None."""
    for pattern, key in _SKIP_PATTERNS:
        if pattern.search(message):
            return key
    return None


# ---------------------------------------------------------------------------
# Tail helper.
# ---------------------------------------------------------------------------


def _read_tail(path: Path, max_bytes: int) -> str:
    """Return at most the last `max_bytes` of `path` decoded utf-8 with replace."""
    if not path.exists():
        return ""
    size = path.stat().st_size
    if size == 0:
        return ""
    start = max(0, size - max_bytes)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    # Decode tolerantly; chop any partial leading line.
    text = data.decode("utf-8", errors="replace")
    if start > 0:
        nl = text.find("\n")
        if nl != -1:
            text = text[nl + 1 :]
    return text


def tail_log(path: Path | str, n: int = 500, max_bytes: int = 512_000) -> List[str]:
    """Return the last `n` lines from the log file using a bounded read."""
    p = Path(path)
    if not p.exists():
        return []
    text = _read_tail(p, max_bytes)
    if not text:
        return []
    lines = text.splitlines()
    return lines[-n:]


# ---------------------------------------------------------------------------
# Parsed-state helpers.
# ---------------------------------------------------------------------------


def parse_line(line: str) -> Optional[Dict[str, Any]]:
    """Best-effort parse of a single log line. Returns a dict or None."""
    m = _LINE_PREFIX.match(line)
    if not m:
        return None
    ts_str = m.group("ts")
    ms = m.group("ms")
    level = m.group("level")
    component = m.group("component").strip()
    body = m.group("msg")
    try:
        ts = datetime.strptime(ts_str + "," + ms, "%Y-%m-%d %H:%M:%S,%f")
    except ValueError:
        ts = None
    return {
        "timestamp": ts.isoformat() if ts else ts_str,
        "ts_obj": ts,
        "level": level,
        "component": component,
        "message": body,
        "raw": line,
    }


def extract_signals(lines: List[str]) -> Dict[str, Dict[str, Any]]:
    """Return the most recent signal payload per symbol seen in `lines`."""
    latest: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        parsed = parse_line(line)
        if not parsed:
            continue
        body = parsed["message"]
        sm = _SIGNAL_RE.search(body)
        if not sm:
            continue
        sym = sm.group("symbol")
        latest[sym] = {
            "symbol": sym,
            "price": float(sm.group("price")),
            "fused": float(sm.group("fused")),
            "ml": float(sm.group("ml")),
            "mom": float(sm.group("mom")),
            "agg": float(sm.group("agg")) if sm.group("agg") is not None else None,
            "timestamp": parsed["timestamp"],
        }
    return latest


def extract_latest_regime(lines: List[str]) -> Optional[Dict[str, Any]]:
    """Most recent AggFactor/Regime/DD line in the tail."""
    for line in reversed(lines):
        parsed = parse_line(line)
        if not parsed:
            continue
        m = _REGIME_RE.search(parsed["message"])
        if m:
            return {
                "agg_factor": float(m.group("agg")),
                "regime": m.group("regime"),
                "drawdown_pct": float(m.group("dd")),
                "slope": float(m.group("slope")),
                "timestamp": parsed["timestamp"],
            }
    return None


def extract_latest_threshold(lines: List[str]) -> Optional[float]:
    """Most recent entry_threshold value observed in tail."""
    for line in reversed(lines):
        m = _ENTRY_THRESHOLD_RE.search(line)
        if m:
            try:
                return float(m.group("th"))
            except ValueError:
                continue
    return None


def extract_latest_equity(lines: List[str]) -> Optional[Tuple[datetime, float]]:
    """Return (ts, equity) for the most recent Equity: $... line."""
    for line in reversed(lines):
        parsed = parse_line(line)
        if not parsed:
            continue
        m = _EQUITY_RE.search(parsed["message"])
        if m:
            return parsed.get("ts_obj"), float(m.group("equity"))
    return None


def extract_equity_curve(
    path: Path | str, hours: int = 24, max_bytes: int = 4_000_000
) -> List[Dict[str, Any]]:
    """Walk the tail of the log and yield equity sample points."""
    p = Path(path)
    if not p.exists():
        return []
    # Heuristic: each equity line is rare (every ~minute), so 4 MB is plenty for 24h.
    text = _read_tail(p, max_bytes)
    if not text:
        return []
    cutoff = datetime.now() - _hours_delta(hours)
    points: List[Dict[str, Any]] = []
    for line in text.splitlines():
        parsed = parse_line(line)
        if not parsed:
            continue
        m = _EQUITY_RE.search(parsed["message"])
        if not m:
            continue
        ts = parsed.get("ts_obj")
        if ts is None:
            continue
        if ts < cutoff:
            continue
        points.append({"ts": int(ts.timestamp()), "equity": float(m.group("equity"))})
    return points


def _hours_delta(hours: int):
    from datetime import timedelta
    return timedelta(hours=max(1, int(hours)))


def tally_skip_reasons(path: Path | str, today_only: bool = True, max_bytes: int = 2_000_000) -> Dict[str, int]:
    """Return canonical skip-reason -> count tally."""
    p = Path(path)
    if not p.exists():
        return {}
    text = _read_tail(p, max_bytes)
    if not text:
        return {}
    today = date.today()
    counts: Dict[str, int] = defaultdict(int)
    for line in text.splitlines():
        parsed = parse_line(line)
        if not parsed:
            continue
        if today_only and parsed.get("ts_obj") and parsed["ts_obj"].date() != today:
            continue
        key = _classify_skip(parsed["message"])
        if key:
            counts[key] += 1
    return dict(counts)


def count_ticks_today(path: Path | str, max_bytes: int = 4_000_000) -> int:
    """Count tick cycles today by counting AggFactor= lines."""
    p = Path(path)
    if not p.exists():
        return 0
    text = _read_tail(p, max_bytes)
    if not text:
        return 0
    today = date.today()
    count = 0
    for line in text.splitlines():
        if "AggFactor=" not in line:
            continue
        parsed = parse_line(line)
        if not parsed:
            continue
        ts = parsed.get("ts_obj")
        if ts and ts.date() == today:
            count += 1
    return count


def last_log_line(path: Path | str) -> Optional[str]:
    """Return the last non-empty line of the log file."""
    lines = tail_log(path, n=20)
    for line in reversed(lines):
        if line.strip():
            return line
    return None


# ---------------------------------------------------------------------------
# Aggregator: a single helper for /api/metrics/signals/live etc.
# ---------------------------------------------------------------------------


def snapshot(path: Path | str, n_lines: int = 2000) -> Dict[str, Any]:
    """Return a single comprehensive snapshot from the tail of the log."""
    lines = tail_log(path, n=n_lines)
    signals = extract_signals(lines)
    regime = extract_latest_regime(lines)
    threshold = extract_latest_threshold(lines)
    equity = extract_latest_equity(lines)
    return {
        "signals": signals,
        "regime": regime,
        "entry_threshold": threshold,
        "equity_value": equity[1] if equity else None,
        "equity_ts": equity[0].isoformat() if equity and equity[0] else None,
        "last_line": lines[-1] if lines else None,
    }
