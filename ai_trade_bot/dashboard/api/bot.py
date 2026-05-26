"""Bot lifecycle + status API."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from dashboard.bot_controller import BotController

bp = Blueprint("bot", __name__)
controller = BotController()


@bp.route("/status", methods=["GET"])
def get_status():
    return jsonify(controller.get_status())


@bp.route("/start", methods=["POST"])
def start_bot():
    return jsonify(controller.start())


@bp.route("/stop", methods=["POST"])
def stop_bot():
    return jsonify(controller.stop())


@bp.route("/restart", methods=["POST"])
def restart_bot():
    """Stop the bot — detached wrapper (run_bot_detached.bat) relaunches it
    in ~30s with whatever config (e.g. new tickers from data/ticker_config.json)
    is on disk. Bot logs and uptime reset; positions on the broker side persist.
    """
    result = controller.stop()
    if isinstance(result, dict):
        result.setdefault("note",
            "Bot stopped. Detached wrapper will relaunch it in ~30s with the "
            "latest data/ticker_config.json merged into the symbol universe."
        )
    return jsonify(result)


@bp.route("/kill-switch", methods=["POST"])
def toggle_kill_switch():
    data = request.get_json(silent=True) or {}
    activate = bool(data.get("activate", True))
    return jsonify(controller.toggle_kill_switch(activate))
