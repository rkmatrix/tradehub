"""Logs API — recent lines from the live bot log."""
from __future__ import annotations

import re
from pathlib import Path

from flask import Blueprint, jsonify, request

from dashboard.log_parser import parse_line, tail_log

bp = Blueprint("logs", __name__)
_LOG_FILE = Path("data/logs/phase26_realtime_live.log")


def _serialize(lines):
    out = []
    for line in lines:
        parsed = parse_line(line)
        if not parsed:
            continue
        # drop datetime objects before JSON-encoding
        parsed.pop("ts_obj", None)
        out.append(parsed)
    return out


@bp.route("/stream", methods=["GET"])
@bp.route("/recent", methods=["GET"])
def recent_logs():
    limit = request.args.get("limit", 200, type=int)
    level = (request.args.get("level") or "").upper().strip()
    lines = tail_log(_LOG_FILE, n=limit)
    entries = _serialize(lines)
    if level:
        entries = [e for e in entries if e.get("level", "").upper() == level]
    return jsonify({"logs": entries[-limit:], "count": len(entries[-limit:])})


@bp.route("/search", methods=["GET"])
def search_logs():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"logs": [], "count": 0})
    limit = request.args.get("limit", 200, type=int)
    pat = re.compile(re.escape(q), re.IGNORECASE)
    # search a wider tail
    lines = tail_log(_LOG_FILE, n=3000)
    matches = [line for line in lines if pat.search(line)]
    entries = _serialize(matches)
    return jsonify({"logs": entries[-limit:], "count": len(entries[-limit:])})
