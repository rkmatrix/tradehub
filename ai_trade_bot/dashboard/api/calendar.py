"""Calendar / events API."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from flask import Blueprint, jsonify, request

from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("calendar", __name__)
_collector = MetricsCollector()


@bp.route("/events", methods=["GET"])
def calendar_events():
    """Upcoming market sessions for the next N days."""
    days = request.args.get("days", 7, type=int)
    return jsonify({"events": _collector.get_calendar(days=days)})


@bp.route("/activity", methods=["GET"])
def calendar_activity():
    """Per-day activity built from today's Alpaca orders."""
    year = request.args.get("year", type=int)
    month = request.args.get("month", type=int)
    if not year or not month:
        now = datetime.now()
        year, month = now.year, now.month

    orders = _collector.get_orders_today()
    daily = defaultdict(lambda: {
        "trades": [],
        "trade_count": 0,
        "total_pnl": 0.0,
        "win_count": 0,
        "loss_count": 0,
    })
    for o in orders:
        submitted = o.get("submitted_at") or o.get("filled_at")
        if not submitted:
            continue
        try:
            d = datetime.fromisoformat(submitted.replace("Z", "+00:00")).date().isoformat()
        except Exception:
            continue
        daily[d]["trades"].append(o)
        daily[d]["trade_count"] += 1
        pnl = o.get("pnl") or 0
        daily[d]["total_pnl"] += pnl
        if pnl > 0:
            daily[d]["win_count"] += 1
        elif pnl < 0:
            daily[d]["loss_count"] += 1

    activity = {
        d: {
            "date": d,
            "trade_count": v["trade_count"],
            "total_pnl": v["total_pnl"],
            "win_count": v["win_count"],
            "loss_count": v["loss_count"],
            "is_profitable": v["total_pnl"] > 0,
        }
        for d, v in daily.items()
    }
    return jsonify({"year": year, "month": month, "activity": activity})


@bp.route("/day/<date>", methods=["GET"])
def day_details(date):
    """Compatibility shim — returns today's orders for the given date if today, else empty."""
    today = datetime.now().date().isoformat()
    if date != today:
        return jsonify({"date": date, "trades": [], "trade_count": 0, "total_pnl": 0.0})
    orders = _collector.get_orders_today()
    total_pnl = sum(o.get("pnl") or 0 for o in orders)
    return jsonify(
        {
            "date": date,
            "trades": orders,
            "trade_count": len(orders),
            "total_pnl": total_pnl,
            "filled_count": sum(1 for o in orders if (o.get("status") or "").lower() == "filled"),
        }
    )
