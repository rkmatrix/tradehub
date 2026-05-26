"""Market data API — search, quotes, history, and market clock."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from dashboard.market_data_provider import MarketDataProvider
from dashboard.metrics_collector import MetricsCollector

bp = Blueprint("market_data", __name__)
_provider = MarketDataProvider()
_collector = MetricsCollector()


@bp.route("/status", methods=["GET"])
def market_status():
    return jsonify(_collector.get_market_clock())


@bp.route("/search", methods=["GET"])
def search_tickers():
    query = (request.args.get("q") or "").strip()
    limit = request.args.get("limit", 20, type=int)
    if not query:
        return jsonify({"results": []})
    return jsonify({"results": _provider.search_tickers(query, limit=limit)})


@bp.route("/ticker/<symbol>/info", methods=["GET"])
def ticker_info(symbol):
    info = _provider.get_ticker_info(symbol)
    if not info:
        return jsonify({"error": "Ticker not found"}), 404
    return jsonify(info)


@bp.route("/ticker/<symbol>/quote", methods=["GET"])
def ticker_quote(symbol):
    quote = _provider.get_quote(symbol)
    if not quote:
        return jsonify({"error": "Quote not available"}), 404
    return jsonify(quote)


@bp.route("/ticker/<symbol>/history", methods=["GET"])
def ticker_history(symbol):
    period = request.args.get("period", "1mo")
    interval = request.args.get("interval", "1d")
    data = _provider.get_historical_data(symbol, period=period, interval=interval)
    return jsonify({"data": data, "symbol": symbol})
