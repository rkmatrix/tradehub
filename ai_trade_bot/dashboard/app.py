"""
Main Dashboard Application

Lightweight Flask + Socket.IO app that wraps the AITradeBot live paper engine.
Endpoints serve live data from Alpaca and the bot log file. A background
broadcaster pushes refreshed metrics over Socket.IO every second.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, render_template
from flask_cors import CORS
from flask_socketio import SocketIO

# Add parent directory to path so we can import sibling packages when running
# from the dashboard directory.
dashboard_dir = Path(__file__).parent
parent_dir = dashboard_dir.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from dashboard.config import config
from dashboard.database import db, init_db

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static",
)

env = os.getenv("FLASK_ENV", "development").lower()
if env not in config:
    env = "development"
app.config.from_object(config[env])

CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")
init_db(app)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Blueprints
# ---------------------------------------------------------------------------
from dashboard.api.bot import bp as bot_bp
from dashboard.api.calendar import bp as calendar_bp
from dashboard.api.logs import bp as logs_bp
from dashboard.api.market_data import bp as market_data_bp
from dashboard.api.metrics import bp as metrics_bp
from dashboard.api.positions import bp as positions_bp
from dashboard.api.ticker_analysis import bp as ticker_analysis_bp
from dashboard.api.tickers import bp as tickers_bp
from dashboard.api.trades import bp as trades_bp

app.register_blueprint(bot_bp, url_prefix="/api/bot")
app.register_blueprint(metrics_bp, url_prefix="/api/metrics")
app.register_blueprint(trades_bp, url_prefix="/api/trades")
app.register_blueprint(logs_bp, url_prefix="/api/logs")
app.register_blueprint(tickers_bp, url_prefix="/api/tickers")
app.register_blueprint(ticker_analysis_bp, url_prefix="/api/ticker")
app.register_blueprint(positions_bp, url_prefix="/api/positions")
app.register_blueprint(market_data_bp, url_prefix="/api/market")
app.register_blueprint(calendar_bp, url_prefix="/api/calendar")


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "service": "AITradingBot Dashboard", "version": "2.0.0"})


# ---------------------------------------------------------------------------
# Socket.IO wiring
# ---------------------------------------------------------------------------
from dashboard.websocket_handler import WebSocketHandler
ws_handler = WebSocketHandler(socketio)


def _broadcaster_loop():
    """Periodically push refreshed bot/metrics/signals to all clients."""
    from dashboard.bot_controller import BotController
    from dashboard.metrics_collector import MetricsCollector

    bot = BotController()
    metrics = MetricsCollector()

    last_signal_payload = None
    while True:
        try:
            status = bot.get_status()
            socketio.emit("bot_update", status)
        except Exception:
            logger.exception("broadcaster: bot status failed")

        try:
            payload = metrics.get_current_metrics()
            socketio.emit("metrics_update", payload)
        except Exception:
            logger.exception("broadcaster: metrics failed")

        try:
            signals = metrics.get_live_signals()
            if signals != last_signal_payload:
                socketio.emit("signals_update", signals)
                last_signal_payload = signals
        except Exception:
            logger.exception("broadcaster: signals failed")

        time.sleep(1.0)


def _start_broadcaster():
    if getattr(app, "_broadcaster_started", False):
        return
    app._broadcaster_started = True
    t = threading.Thread(target=_broadcaster_loop, name="dashboard-broadcaster", daemon=True)
    t.start()


_start_broadcaster()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.getenv("PORT", 5050))
    socketio.run(app, debug=False, host="0.0.0.0", port=port, use_reloader=False)
