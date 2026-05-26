"""Read-only SQLite queries that power the dashboard.

Kept separate from the engine's persistence layer so the dashboard can never
accidentally write to the trade log. Every function here returns a pandas DataFrame
ready for Streamlit display.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd


def _connect_ro(db_path: str) -> sqlite3.Connection:
    """Open the SQLite DB read-only via URI so the dashboard can't corrupt state."""
    p = Path(db_path).resolve()
    uri = f"file:{p.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def db_exists(db_path: str) -> bool:
    return Path(db_path).exists()


def kpis(db_path: str) -> dict[str, Any]:
    """High-level numbers for the top-row KPI strip."""
    out: dict[str, Any] = {
        "latest_equity": None,
        "day_pnl_pct": None,
        "day_pnl_dollars": None,
        "week_drawdown_pct": None,
        "open_trades": 0,
        "closed_trades": 0,
        "total_decisions": 0,
        "decisions_last_hour": 0,
        "trades_today": 0,
        "circuit_state": "ok",
    }
    if not db_exists(db_path):
        return out
    conn = _connect_ro(db_path)
    try:
        # latest equity + day open + 7d peak
        row = conn.execute(
            "SELECT equity, ts_utc FROM account_equity_history ORDER BY ts_utc DESC LIMIT 1"
        ).fetchone()
        if row:
            out["latest_equity"] = float(row["equity"])
            today = datetime.now(UTC).date().isoformat()
            day_open = conn.execute(
                "SELECT equity FROM account_equity_history WHERE ts_utc LIKE ? "
                "ORDER BY ts_utc ASC LIMIT 1",
                (f"{today}%",),
            ).fetchone()
            if day_open:
                start_eq = float(day_open["equity"])
                out["day_pnl_dollars"] = out["latest_equity"] - start_eq
                if start_eq > 0:
                    out["day_pnl_pct"] = (out["latest_equity"] - start_eq) / start_eq
            peak_row = conn.execute(
                "SELECT MAX(equity) AS peak FROM account_equity_history "
                "WHERE ts_utc >= datetime('now', '-7 days')"
            ).fetchone()
            if peak_row and peak_row["peak"]:
                peak = float(peak_row["peak"])
                if peak > 0:
                    out["week_drawdown_pct"] = max(0.0, (peak - out["latest_equity"]) / peak)
        out["open_trades"] = int(
            conn.execute("SELECT COUNT(*) AS c FROM trades WHERE closed_utc IS NULL").fetchone()["c"]
        )
        out["closed_trades"] = int(
            conn.execute("SELECT COUNT(*) AS c FROM trades WHERE closed_utc IS NOT NULL").fetchone()["c"]
        )
        out["total_decisions"] = int(conn.execute("SELECT COUNT(*) AS c FROM decisions").fetchone()["c"])
        out["decisions_last_hour"] = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM decisions WHERE ts_utc >= datetime('now', '-1 hour')"
            ).fetchone()["c"]
        )
        today_iso = datetime.now(UTC).date().isoformat()
        out["trades_today"] = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM trades WHERE opened_utc LIKE ?",
                (f"{today_iso}%",),
            ).fetchone()["c"]
        )
    finally:
        conn.close()
    return out


def equity_curve(db_path: str) -> pd.DataFrame:
    if not db_exists(db_path):
        return pd.DataFrame(columns=["ts", "equity"])
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            "SELECT ts_utc, equity FROM account_equity_history ORDER BY ts_utc ASC"
        ).fetchall()
    finally:
        conn.close()
    df = pd.DataFrame([dict(r) for r in rows])
    if df.empty:
        return pd.DataFrame(columns=["ts", "equity"])
    df["ts"] = pd.to_datetime(df["ts_utc"])
    return df[["ts", "equity"]]


def open_positions(db_path: str) -> pd.DataFrame:
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            "SELECT id, opened_utc, symbol, strategy, regime_at_entry, legs_json, "
            "credit_or_debit, max_loss, max_profit, entry_greeks_json, rationale, broker_order_id "
            "FROM trades WHERE closed_utc IS NULL ORDER BY opened_utc DESC"
        ).fetchall()
    finally:
        conn.close()
    return _trades_rows_to_df(rows, include_close=False)


def closed_trades(db_path: str, limit: int = 200) -> pd.DataFrame:
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            "SELECT id, opened_utc, closed_utc, symbol, strategy, regime_at_entry, legs_json, "
            "credit_or_debit, max_loss, max_profit, entry_greeks_json, exit_reason, "
            "realized_pnl, broker_order_id, rationale "
            "FROM trades WHERE closed_utc IS NOT NULL ORDER BY closed_utc DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return _trades_rows_to_df(rows, include_close=True)


def _trades_rows_to_df(rows: list[sqlite3.Row], include_close: bool) -> pd.DataFrame:
    records: list[dict[str, Any]] = []
    for r in rows:
        legs = json.loads(r["legs_json"])
        try:
            greeks = json.loads(r["entry_greeks_json"])
        except (TypeError, KeyError):
            greeks = {}
        leg_summary = " / ".join(
            f"{leg['side'][:1].upper()}{leg['right'][:1].upper()}{leg['strike']:.0f}"
            for leg in legs
        )
        expiry = legs[0].get("expiry") if legs else None
        rec: dict[str, Any] = {
            "id": r["id"],
            "opened": r["opened_utc"],
            "symbol": r["symbol"],
            "strategy": r["strategy"],
            "regime_at_entry": r["regime_at_entry"],
            "legs": leg_summary,
            "expiry": expiry,
            "credit_or_debit": r["credit_or_debit"],
            "max_loss": r["max_loss"],
            "max_profit": r["max_profit"],
            "delta": greeks.get("delta", 0.0),
            "vega": greeks.get("vega", 0.0),
            "theta": greeks.get("theta", 0.0),
            "rationale": r["rationale"],
            "broker_order_id": r["broker_order_id"],
        }
        if include_close:
            rec["closed"] = r["closed_utc"]
            rec["exit_reason"] = r["exit_reason"]
            rec["realized_pnl"] = r["realized_pnl"]
        records.append(rec)
    return pd.DataFrame(records)


def recent_decisions(db_path: str, limit: int = 200, action_filter: str | None = None) -> pd.DataFrame:
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        if action_filter and action_filter != "all":
            rows = conn.execute(
                "SELECT ts_utc, symbol, regime, strategy_considered, conviction, action, reason "
                "FROM decisions WHERE action = ? ORDER BY ts_utc DESC LIMIT ?",
                (action_filter, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT ts_utc, symbol, regime, strategy_considered, conviction, action, reason "
                "FROM decisions ORDER BY ts_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
    finally:
        conn.close()
    df = pd.DataFrame([dict(r) for r in rows])
    if not df.empty:
        df = df.rename(columns={
            "ts_utc": "ts", "strategy_considered": "strategy",
        })
    return df


def latest_regime_per_symbol(db_path: str) -> pd.DataFrame:
    """Most recent regime classification per symbol from the scan-action decisions.

    Only looks at action='scan' rows — those carry the full regime_snapshot context
    (iv_rank, adx, trend, RV, days-to-earnings). Other actions (enter/exit/skip)
    don't necessarily include the snapshot.
    """
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            """
            SELECT d.symbol, d.regime, d.ts_utc, d.context_json
            FROM decisions d
            INNER JOIN (
                SELECT symbol, MAX(ts_utc) AS max_ts FROM decisions
                WHERE action = 'scan'
                GROUP BY symbol
            ) latest ON latest.symbol = d.symbol AND latest.max_ts = d.ts_utc
            ORDER BY d.symbol ASC
            """
        ).fetchall()
    finally:
        conn.close()
    records: list[dict[str, Any]] = []
    for r in rows:
        try:
            ctx = json.loads(r["context_json"])
            snap = ctx.get("regime_snapshot", {}) if isinstance(ctx, dict) else {}
        except json.JSONDecodeError:
            snap = {}
        records.append({
            "symbol": r["symbol"],
            "regime": r["regime"],
            "iv_rank": snap.get("iv_rank"),
            "iv_rank_source": snap.get("iv_rank_source"),
            "adx": snap.get("adx"),
            "trend": snap.get("trend_direction"),
            "rv_20d": snap.get("rv_20d"),
            "days_to_earnings": snap.get("days_to_earnings"),
            "last_seen": r["ts_utc"],
        })
    return pd.DataFrame(records)


def realized_pnl_by_strategy(db_path: str) -> pd.DataFrame:
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            """
            SELECT strategy,
                   COUNT(*) as closed_trades,
                   SUM(realized_pnl) as total_pnl,
                   SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
                   SUM(CASE WHEN realized_pnl <= 0 THEN 1 ELSE 0 END) as losses,
                   AVG(CASE WHEN realized_pnl > 0 THEN realized_pnl END) as avg_win,
                   AVG(CASE WHEN realized_pnl <= 0 THEN realized_pnl END) as avg_loss
            FROM trades WHERE closed_utc IS NOT NULL AND realized_pnl IS NOT NULL
            GROUP BY strategy
            """
        ).fetchall()
    finally:
        conn.close()
    return pd.DataFrame([dict(r) for r in rows])


def bot_freshness(db_path: str) -> dict[str, Any]:
    """Tell the user whether the bot is actually running by checking decision recency."""
    if not db_exists(db_path):
        return {"status": "no_db", "last_decision": None, "minutes_since": None}
    conn = _connect_ro(db_path)
    try:
        row = conn.execute("SELECT MAX(ts_utc) AS ts FROM decisions").fetchone()
    finally:
        conn.close()
    last = row["ts"] if row else None
    if not last:
        return {"status": "no_activity", "last_decision": None, "minutes_since": None}
    last_dt = datetime.fromisoformat(last)
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=UTC)
    minutes = (datetime.now(UTC) - last_dt).total_seconds() / 60.0
    if minutes < 10:
        status = "live"
    elif minutes < 60:
        status = "stale"
    else:
        status = "offline"
    return {"status": status, "last_decision": last, "minutes_since": minutes}


def decisions_per_hour(db_path: str, hours: int = 24) -> pd.DataFrame:
    """Decision volume binned by hour, for the activity chart."""
    if not db_exists(db_path):
        return pd.DataFrame()
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute(
            """
            SELECT strftime('%Y-%m-%d %H:00:00', ts_utc) AS hour,
                   action,
                   COUNT(*) AS n
            FROM decisions
            WHERE ts_utc >= datetime('now', ?)
            GROUP BY hour, action
            ORDER BY hour ASC
            """,
            (f"-{hours} hours",),
        ).fetchall()
    finally:
        conn.close()
    df = pd.DataFrame([dict(r) for r in rows])
    if df.empty:
        return df
    df["hour"] = pd.to_datetime(df["hour"])
    return df


def all_symbols_seen(db_path: str) -> list[str]:
    if not db_exists(db_path):
        return []
    conn = _connect_ro(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT symbol FROM decisions ORDER BY symbol").fetchall()
    finally:
        conn.close()
    return [r["symbol"] for r in rows if r["symbol"] != "(none)"]


def equity_curve_with_drawdown(db_path: str) -> pd.DataFrame:
    df = equity_curve(db_path)
    if df.empty:
        return df
    df["peak"] = df["equity"].cummax()
    df["drawdown_pct"] = (df["peak"] - df["equity"]) / df["peak"]
    return df
