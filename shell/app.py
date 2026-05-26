"""TradeHub shell — unified dashboard over the 4 project agents.

The shell is a thin Flask app that never imports project code. Each project is
wrapped by an adapter in shell/agents/<project>.py that reads the project's DB
or HTTP API directly. The same adapter feeds the home summary, the per-agent
page, and the JSON API used for AJAX refresh.

Routes:
    GET  /                  → home: 4-agent summary
    GET  /agent/<id>        → per-agent detail page
    GET  /api/agents        → JSON: snapshot of all agents
    GET  /api/agents/<id>   → JSON: snapshot of one agent
    GET  /api/health        → JSON: shallow uptime probe (legacy)
    GET  /healthz           → JSON: shell-itself liveness
"""
from __future__ import annotations

import os
import socket
from dataclasses import asdict
from datetime import datetime
from urllib.error import URLError
from urllib.request import urlopen

from flask import Flask, jsonify, render_template, abort, request

from shell.agents import REGISTRY, get_agent
from shell.monitor import MONITOR, Severity, start_poller
from shell.monitor.notifier import notify_custom


AI_TRADE_BOT_URL  = os.getenv("AI_TRADE_BOT_URL",  "http://127.0.0.1:5051")
MARKET_AGENTS_URL = os.getenv("MARKET_AGENTS_URL", "http://127.0.0.1:5052")
STRATEGY_LAB_URL  = os.getenv("STRATEGY_LAB_URL",  "http://127.0.0.1:5053")
OPTIONS_BOT_URL   = os.getenv("OPTIONS_BOT_URL",   "http://127.0.0.1:5054")


app = Flask(__name__)

# Kick off the master monitor as soon as the app is imported. Idempotent.
start_poller()


@app.context_processor
def _inject_globals() -> dict:
    """Available in every template — drives the persistent agent dropdown."""
    return {
        "AGENTS": REGISTRY,
        "shell_now": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
    }


# ─── Pages ────────────────────────────────────────────────────────────────────

@app.route("/")
def home():
    return render_template("home.html", page_id="home")


@app.route("/agent/<agent_id>")
def agent_page(agent_id: str):
    agent = get_agent(agent_id)
    if agent is None:
        abort(404)
    return render_template("agent.html", agent=agent, page_id=f"agent:{agent_id}")


@app.route("/manager")
def manager_page():
    return render_template("manager.html", page_id="manager")


# ─── JSON API ─────────────────────────────────────────────────────────────────

@app.route("/api/agents")
def api_agents():
    return jsonify({
        "ok": True,
        "agents": [_serialize(a, a.snapshot()) for a in REGISTRY],
    })


@app.route("/api/agents/<agent_id>")
def api_agent(agent_id: str):
    agent = get_agent(agent_id)
    if agent is None:
        return jsonify({"ok": False, "error": "unknown agent"}), 404
    return jsonify({"ok": True, "agent": _serialize(agent, agent.snapshot())})


@app.route("/api/manager")
def api_manager():
    """Full monitor state — latest poll, active concerns, event log, per-agent history."""
    state = MONITOR.snapshot_for_api()
    # Light agent metadata so the UI doesn't have to fan out a second call.
    state["agents_meta"] = [
        {"id": a.id, "name": a.name, "accent": a.accent, "logo": a.logo, "native_url": a.native_url}
        for a in REGISTRY
    ]
    return jsonify({"ok": True, **state})


@app.route("/api/manager/test-alert", methods=["POST"])
def api_manager_test_alert():
    """Manually fire one alert through the notifier — confirms Telegram is wired up."""
    body = request.get_json(silent=True) or {}
    agent_id = body.get("agent_id", "tradehub")
    sev_raw = (body.get("severity") or "info").lower()
    severity = {"info": Severity.INFO, "warn": Severity.WARN, "crit": Severity.CRIT}.get(sev_raw, Severity.INFO)
    msg = body.get("message", "manual test alert from /api/manager/test-alert")
    notify_custom(agent_id, "test_alert", severity, msg)
    return jsonify({"ok": True, "sent": True, "agent_id": agent_id, "severity": severity.value})


@app.route("/api/health")
def api_health():
    """Shallow probe — does each project's HTTP dashboard answer?"""
    apps = []
    for a in REGISTRY:
        h = _probe(a.native_url)
        apps.append({"id": a.id, "name": a.name, "url": a.native_url, **h})
    return jsonify({"ok": True, "apps": apps})


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True, "service": "tradehub_shell"})


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _serialize(agent, snap) -> dict:
    return {
        "id": agent.id,
        "name": agent.name,
        "accent": agent.accent,
        "logo": agent.logo,
        "description": agent.description,
        "native_url": agent.native_url,
        "health": {
            "status": snap.health.status,
            "last_seen_utc": snap.health.last_seen_utc.isoformat() if snap.health.last_seen_utc else None,
            "minutes_since": snap.health.minutes_since,
            "error": snap.health.error,
        },
        "kpis": [asdict(k) for k in snap.kpis],
        "recent_activity": [
            {**asdict(r), "ts_utc": r.ts_utc.isoformat()} for r in snap.recent_activity
        ],
        "equity_curve": [
            {"ts_utc": p.ts_utc.isoformat(), "equity": p.equity} for p in snap.equity_curve
        ],
        "notes": snap.notes,
    }


def _probe(url: str, timeout: float = 1.5) -> dict:
    try:
        with urlopen(url, timeout=timeout) as r:
            return {"up": True, "status": r.status}
    except URLError as e:
        return {"up": False, "error": str(e.reason if hasattr(e, "reason") else e)}
    except socket.timeout:
        return {"up": False, "error": "timeout"}
    except Exception as e:
        return {"up": False, "error": str(e)}
