"""
WebSocket Handler for the dashboard.

Now does only connection management + helper broadcast methods. The actual
periodic broadcasting is wired in `dashboard/app.py::_broadcaster_loop`.
"""
from __future__ import annotations

import logging

from flask_socketio import emit

logger = logging.getLogger(__name__)


class WebSocketHandler:
    def __init__(self, socketio):
        self.socketio = socketio
        self._register()

    def _register(self):
        @self.socketio.on("connect")
        def _on_connect(auth=None):  # noqa: ARG001
            logger.info("WebSocket client connected")
            emit("connected", {"message": "Connected to dashboard"})

        @self.socketio.on("disconnect")
        def _on_disconnect():
            logger.info("WebSocket client disconnected")

    # Convenience broadcasters (also called from blueprints if desired).
    def broadcast(self, event: str, payload):
        self.socketio.emit(event, payload)
