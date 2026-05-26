"""Positions API."""
from __future__ import annotations

from flask import Blueprint, jsonify

from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("positions", __name__)
_collector = MetricsCollector()


@bp.route("", methods=["GET"])
def list_positions():
    positions = _collector.get_positions()
    notional = sum(abs(p.get("market_value") or 0) for p in positions)
    return jsonify({"positions": positions, "count": len(positions), "total_notional": notional})
