"""Metrics API — live KPIs, signals, skip reasons, equity curve."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("metrics", __name__)
_collector = MetricsCollector()


@bp.route("/current", methods=["GET"])
def current_metrics():
    return jsonify(_collector.get_current_metrics())


@bp.route("/history", methods=["GET"])
def history():
    """Historical equity curve (live)."""
    hours = request.args.get("hours", 24, type=int)
    return jsonify({"metrics": _collector.get_equity_curve(hours=hours)})


@bp.route("/signals/live", methods=["GET"])
def signals_live():
    return jsonify(_collector.get_live_signals())


@bp.route("/skip-reasons", methods=["GET"])
def skip_reasons():
    counts = _collector.get_skip_reasons()
    return jsonify({"counts": counts, "total": sum(counts.values())})


@bp.route("/equity-curve", methods=["GET"])
def equity_curve():
    hours = request.args.get("hours", 24, type=int)
    return jsonify({"curve": _collector.get_equity_curve(hours=hours), "hours": hours})
