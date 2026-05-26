"""Trades API — today's Alpaca orders."""
from __future__ import annotations

import csv
import io
from datetime import datetime

from flask import Blueprint, jsonify, request, send_file

from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("trades", __name__)
_collector = MetricsCollector()


@bp.route("", methods=["GET"])
def list_trades():
    symbol = (request.args.get("symbol") or "").upper().strip()
    status = (request.args.get("status") or "").lower().strip()
    limit = request.args.get("limit", 100, type=int)
    orders = _collector.get_orders_today()
    if symbol:
        orders = [o for o in orders if (o.get("symbol") or "").upper() == symbol]
    if status:
        orders = [o for o in orders if (o.get("status") or "").lower() == status]
    return jsonify({"trades": orders[:limit], "count": len(orders[:limit])})


@bp.route("/export", methods=["GET"])
def export_trades():
    orders = _collector.get_orders_today()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "symbol",
            "side",
            "qty",
            "filled_qty",
            "type",
            "status",
            "limit_price",
            "filled_avg_price",
            "submitted_at",
            "filled_at",
            "pnl",
        ]
    )
    for o in orders:
        writer.writerow(
            [
                o.get("symbol"),
                o.get("side"),
                o.get("qty"),
                o.get("filled_qty"),
                o.get("type"),
                o.get("status"),
                o.get("limit_price"),
                o.get("filled_avg_price"),
                o.get("submitted_at"),
                o.get("filled_at"),
                o.get("pnl"),
            ]
        )
    buf.seek(0)
    return send_file(
        io.BytesIO(buf.getvalue().encode("utf-8")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"trades_{datetime.now().strftime('%Y%m%d')}.csv",
    )
