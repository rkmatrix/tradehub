"""SQLite schema for the decision/trade log.

Every decision (skipped, entered, managed, exited) writes a row with enough context
to replay the choice: regime label + all sub-scores, Greeks snapshot, conviction,
chosen strikes, rationale text. Anything that affects a trading decision is logged.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    symbol TEXT NOT NULL,
    regime TEXT NOT NULL,
    strategy_considered TEXT NOT NULL,
    conviction REAL,
    action TEXT NOT NULL,            -- enter | skip | manage | exit
    reason TEXT NOT NULL,
    context_json TEXT NOT NULL       -- full snapshot: scores, greeks, chain stats, limits
);
CREATE INDEX IF NOT EXISTS idx_decisions_symbol_ts ON decisions(symbol, ts_utc);
CREATE INDEX IF NOT EXISTS idx_decisions_action_ts ON decisions(action, ts_utc);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opened_utc TEXT NOT NULL,
    closed_utc TEXT,
    symbol TEXT NOT NULL,
    strategy TEXT NOT NULL,
    regime_at_entry TEXT NOT NULL,
    legs_json TEXT NOT NULL,         -- list of {side,type,strike,expiry,qty,fill_price}
    credit_or_debit REAL NOT NULL,   -- positive=credit, negative=debit
    max_loss REAL NOT NULL,
    max_profit REAL NOT NULL,
    entry_greeks_json TEXT NOT NULL,
    exit_reason TEXT,
    realized_pnl REAL,
    broker_order_id TEXT,
    rationale TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trades_symbol_strategy ON trades(symbol, strategy);
CREATE INDEX IF NOT EXISTS idx_trades_open ON trades(closed_utc) WHERE closed_utc IS NULL;

CREATE TABLE IF NOT EXISTS iv_history (
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,              -- ISO date (NY market date)
    atm_iv_30d REAL NOT NULL,
    realized_vol_20d REAL,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS earnings_calendar (
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,              -- ISO date of earnings
    timing TEXT NOT NULL,            -- 'bmo' | 'amc' | 'unknown'
    fetched_utc TEXT NOT NULL,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS account_equity_history (
    ts_utc TEXT PRIMARY KEY,
    equity REAL NOT NULL,
    buying_power REAL NOT NULL
);
"""


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def init_db(db_path: str | Path) -> None:
    """Create schema if missing. WAL mode for concurrent reads while engine writes."""
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(p) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)


@contextmanager
def connect(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    p = Path(db_path)
    conn = sqlite3.connect(p, isolation_level=None)  # autocommit; we batch via transactions explicitly
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def log_decision(
    db_path: str | Path,
    *,
    symbol: str,
    regime: str,
    strategy_considered: str,
    action: str,
    reason: str,
    context: dict[str, Any],
    conviction: float | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO decisions
            (ts_utc, symbol, regime, strategy_considered, conviction, action, reason, context_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _utcnow_iso(),
                symbol,
                regime,
                strategy_considered,
                conviction,
                action,
                reason,
                json.dumps(context, default=str),
            ),
        )


def record_trade_open(
    db_path: str | Path,
    *,
    symbol: str,
    strategy: str,
    regime_at_entry: str,
    legs: list[dict[str, Any]],
    credit_or_debit: float,
    max_loss: float,
    max_profit: float,
    entry_greeks: dict[str, float],
    broker_order_id: str | None,
    rationale: str,
) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO trades
            (opened_utc, symbol, strategy, regime_at_entry, legs_json,
             credit_or_debit, max_loss, max_profit, entry_greeks_json,
             broker_order_id, rationale)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _utcnow_iso(),
                symbol,
                strategy,
                regime_at_entry,
                json.dumps(legs, default=str),
                credit_or_debit,
                max_loss,
                max_profit,
                json.dumps(entry_greeks),
                broker_order_id,
                rationale,
            ),
        )
        trade_id = cur.lastrowid
        assert trade_id is not None
        return trade_id


def record_trade_close(
    db_path: str | Path,
    trade_id: int,
    *,
    exit_reason: str,
    realized_pnl: float,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE trades SET closed_utc=?, exit_reason=?, realized_pnl=? WHERE id=?",
            (_utcnow_iso(), exit_reason, realized_pnl, trade_id),
        )
