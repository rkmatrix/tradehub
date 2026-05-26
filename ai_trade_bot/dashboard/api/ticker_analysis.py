"""Ticker analysis API — overview, performance, charts."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from dashboard.market_data_provider import MarketDataProvider
from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("ticker_analysis", __name__)
_provider = MarketDataProvider()
_collector = MetricsCollector()


def _build_analysis(symbol: str):
    info = _provider.get_ticker_info(symbol)
    if not info:
        return None
    orders = [o for o in _collector.get_orders_today() if (o.get("symbol") or "").upper() == symbol]
    positions = [p for p in _collector.get_positions() if (p.get("symbol") or "").upper() == symbol]
    filled = [o for o in orders if (o.get("status") or "").lower() == "filled"]
    wins = sum(1 for o in filled if (o.get("pnl") or 0) > 0)
    win_rate = wins / max(1, len(filled)) if filled else 0.0
    total_pnl = sum((o.get("pnl") or 0) for o in filled)
    return {
        "symbol": symbol,
        "overview": info,
        "performance": {
            "win_rate": win_rate,
            "total_trades": len(filled),
            "cumulative_pnl": total_pnl,
        },
        "positions": positions,
        "trades": orders,
    }


@bp.route("/<symbol>", methods=["GET"])
def ticker_summary(symbol):
    symbol = symbol.upper().strip()
    data = _build_analysis(symbol)
    if not data:
        return jsonify({"error": "Ticker not found"}), 404
    return jsonify(data)


@bp.route("/<symbol>/analysis", methods=["GET"])
def ticker_analysis(symbol):
    return ticker_summary(symbol)


@bp.route("/<symbol>/chart-data", methods=["GET"])
def chart_data(symbol):
    symbol = symbol.upper().strip()
    period = request.args.get("period", "1mo")
    interval = request.args.get("interval", "1d")
    period_map = {
        "1d": ("1d", "5m"),
        "1w": ("5d", "1h"),
        "1m": ("1mo", "1d"),
        "3m": ("3mo", "1d"),
        "6m": ("6mo", "1d"),
        "1y": ("1y", "1d"),
        "5y": ("5y", "1wk"),
    }
    if period in period_map:
        period, interval = period_map[period]
    bars = _provider.get_historical_data(symbol, period=period, interval=interval)
    return jsonify({"candles": bars, "symbol": symbol, "period": period, "interval": interval})
