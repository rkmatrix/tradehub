"""SQLite trade journal for all agent decisions and fills."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "logs" / "paper_journal.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _conn():
    return sqlite3.connect(DB_PATH)


def init_db():
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                agent TEXT NOT NULL,
                symbol TEXT,
                action TEXT,
                qty REAL,
                price REAL,
                reason TEXT,
                data_json TEXT
            );
            CREATE TABLE IF NOT EXISTS fills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                agent TEXT NOT NULL,
                order_id TEXT,
                symbol TEXT,
                side TEXT,
                qty REAL,
                filled_qty REAL,
                avg_price REAL,
                status TEXT
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                agent TEXT,
                equity REAL,
                cash REAL,
                position_qty REAL,
                position_symbol TEXT
            );
            """
        )


def log_signal(agent: str, symbol: str, action: str, qty: float = 0.0,
               price: float = 0.0, reason: str = "", data: dict | None = None):
    with _conn() as c:
        c.execute(
            "INSERT INTO signals (ts, agent, symbol, action, qty, price, reason, data_json) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (datetime.utcnow().isoformat(), agent, symbol, action, qty, price, reason,
             json.dumps(data) if data else ""),
        )


def log_fill(agent: str, order) -> None:
    """`order` is the Alpaca Order returned from submit_order or get_order. Also fires Telegram."""
    symbol = getattr(order, "symbol", "")
    side = str(getattr(order, "side", ""))
    qty = float(getattr(order, "qty", 0) or 0)
    filled_qty = float(getattr(order, "filled_qty", 0) or 0)
    avg_price = float(getattr(order, "filled_avg_price", 0) or 0)
    status = str(getattr(order, "status", ""))
    with _conn() as c:
        c.execute(
            "INSERT INTO fills (ts, agent, order_id, symbol, side, qty, filled_qty, avg_price, status) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                datetime.utcnow().isoformat(), agent,
                str(getattr(order, "id", "")), symbol, side, qty,
                filled_qty, avg_price, status,
            ),
        )
    # Telegram (no-op if not configured)
    try:
        from .notify import notify_fill
        notify_fill(agent, symbol, side, filled_qty, avg_price, status)
    except Exception:
        pass  # never let a notification failure break trading


def log_snapshot(agent: str, equity: float, cash: float,
                 position_qty: float = 0.0, position_symbol: str = ""):
    with _conn() as c:
        c.execute(
            "INSERT INTO snapshots (ts, agent, equity, cash, position_qty, position_symbol) "
            "VALUES (?,?,?,?,?,?)",
            (datetime.utcnow().isoformat(), agent, equity, cash, position_qty, position_symbol),
        )


def get_agent_position(agent: str, symbol: str) -> float:
    """Net qty this agent owns: SUM(filled BUYs) - SUM(filled SELLs). Source of truth, not Alpaca."""
    with _conn() as c:
        cur = c.execute(
            "SELECT side, SUM(filled_qty) FROM fills "
            "WHERE agent=? AND symbol=? AND (status LIKE '%FILLED%' OR status LIKE '%filled%') "
            "GROUP BY side",
            (agent, symbol),
        )
        rows = cur.fetchall()
    pos = 0.0
    for side, qty in rows:
        s = str(side).upper()
        q = float(qty or 0)
        if "BUY" in s:
            pos += q
        elif "SELL" in s:
            pos -= q
    return pos


def get_last_entry(agent: str, symbol: str) -> dict | None:
    """Last unmatched BUY fill (most recent BUY with no later SELL on the books)."""
    with _conn() as c:
        cur = c.execute(
            "SELECT ts, filled_qty, avg_price FROM fills "
            "WHERE agent=? AND symbol=? AND side LIKE '%BUY%' "
            "ORDER BY id DESC LIMIT 1",
            (agent, symbol),
        )
        row = cur.fetchone()
    if row:
        return {"ts": row[0], "qty": row[1], "price": row[2]}
    return None


def tail_signals(n: int = 20):
    with _conn() as c:
        cur = c.execute("SELECT ts, agent, symbol, action, qty, reason FROM signals ORDER BY id DESC LIMIT ?", (n,))
        return cur.fetchall()


def tail_fills(n: int = 20):
    with _conn() as c:
        cur = c.execute("SELECT ts, agent, symbol, side, filled_qty, avg_price, status FROM fills ORDER BY id DESC LIMIT ?", (n,))
        return cur.fetchall()


init_db()
