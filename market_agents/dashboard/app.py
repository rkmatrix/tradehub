"""MarketAgents dashboard — read-only cockpit over paper_journal.db + Alpaca account.

Read-only by design: this never submits orders. Trading is driven by the scheduled
run_paper_open / run_paper_close scripts; the dashboard is just a viewer.
"""
from __future__ import annotations

import sqlite3
import traceback
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template

from live.broker import get_trading_client
from live.journal import DB_PATH, get_agent_position, tail_fills, tail_signals


# Mirrored from run_paper_close.py / weekly_review.py.
# Keep in sync if you change agent registrations there.
AGENTS = [
    {"name": "OvernightGap", "symbol": "QQQ",  "allocated": 5_000},
    {"name": "RSI2",         "symbol": "IWM",  "allocated": 5_000},
    {"name": "Wheel",        "symbol": "AAPL", "allocated": 32_000},
]


app = Flask(__name__)


@app.route("/")
def index():
    return render_template("index.html", agents=AGENTS)


@app.route("/api/account")
def api_account():
    try:
        client = get_trading_client()
        a = client.get_account()
        clock = client.get_clock()
        return jsonify({
            "ok": True,
            "status":       a.status,
            "equity":       float(a.equity),
            "cash":         float(a.cash),
            "buying_power": float(a.buying_power),
            "market_open":  clock.is_open,
            "next_open":    clock.next_open.isoformat() if clock.next_open else None,
            "next_close":   clock.next_close.isoformat() if clock.next_close else None,
            "as_of":        datetime.utcnow().isoformat(timespec="seconds") + "Z",
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "trace": traceback.format_exc()}), 500


@app.route("/api/agents")
def api_agents():
    """Per-agent position from the journal (source of truth) + last fill timestamps."""
    out = []
    for ag in AGENTS:
        try:
            qty = get_agent_position(ag["name"], ag["symbol"])
        except Exception as e:
            qty = None
            err = str(e)
        else:
            err = None
        out.append({
            "name":      ag["name"],
            "symbol":    ag["symbol"],
            "allocated": ag["allocated"],
            "position":  qty,
            "error":     err,
        })
    return jsonify({"ok": True, "agents": out})


@app.route("/api/positions")
def api_positions():
    """Full Alpaca positions (account-level; not necessarily managed by an agent)."""
    try:
        client = get_trading_client()
        rows = []
        for p in client.get_all_positions():
            rows.append({
                "symbol":         p.symbol,
                "qty":            float(p.qty),
                "avg_entry":      float(p.avg_entry_price),
                "market_value":   float(p.market_value),
                "unrealized_pl":  float(p.unrealized_pl),
                "unrealized_plpc": float(p.unrealized_plpc),
            })
        return jsonify({"ok": True, "positions": rows})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/signals")
def api_signals():
    try:
        rows = tail_signals(30)
        out = [
            {"ts": ts, "agent": ag, "symbol": sym, "action": action,
             "qty": qty, "reason": reason}
            for (ts, ag, sym, action, qty, reason) in rows
        ]
        return jsonify({"ok": True, "signals": out})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/fills")
def api_fills():
    try:
        rows = tail_fills(30)
        out = [
            {"ts": ts, "agent": ag, "symbol": sym, "side": side,
             "filled_qty": fqty, "avg_price": px, "status": st}
            for (ts, ag, sym, side, fqty, px, st) in rows
        ]
        return jsonify({"ok": True, "fills": out})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/journal_summary")
def api_journal_summary():
    """Aggregate counts from the journal so the landing page can show heartbeat-like stats."""
    try:
        with sqlite3.connect(DB_PATH) as c:
            n_signals = c.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
            n_fills   = c.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
            last_sig  = c.execute("SELECT MAX(ts) FROM signals").fetchone()[0]
            last_fill = c.execute("SELECT MAX(ts) FROM fills").fetchone()[0]
        return jsonify({
            "ok": True,
            "signals_total": n_signals,
            "fills_total":   n_fills,
            "last_signal":   last_sig,
            "last_fill":     last_fill,
            "db_path":       str(DB_PATH),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True, "service": "market_agents_dashboard"})
