"""
Opening Range Bot -- Dedicated Telegram Notification System
Sends trade execution alerts, exit alerts, and daily summaries.
Uses the same TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID env vars.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.request
import urllib.parse
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ENABLED = os.getenv("TELEGRAM_ENABLED", "true").lower() == "true"


def _send(text: str) -> bool:
    if not ENABLED or not BOT_TOKEN or not CHAT_ID:
        logger.debug("Telegram not configured or disabled; skipping send.")
        return False
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        payload = urllib.parse.urlencode({
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
        }).encode()
        req = urllib.request.Request(url, data=payload)
        urllib.request.urlopen(req, timeout=10)
        return True
    except Exception as e:
        logger.error("Telegram send failed: %s", e)
        return False


def send_trade_entry_alert(
    symbol: str,
    direction: str,
    entry_price: float,
    stop_loss: float,
    target_t1: float,
    target_t2: float,
    setup_grade: str,
    confidence: float,
    agents_agreed: int,
    agents_total: int,
    regime: str,
    htf_trend: str,
    risk_dollars: float,
    risk_pct: float,
    position_size: float,
) -> bool:
    stop_pct = abs(entry_price - stop_loss) / entry_price * 100 if entry_price > 0 else 0

    text = (
        f"<b>OR BOT -- TRADE EXECUTED</b>\n"
        f"\n"
        f"Symbol: <b>{symbol}</b>\n"
        f"Direction: <b>{direction}</b>\n"
        f"Entry: ${entry_price:.2f}\n"
        f"Stop Loss: ${stop_loss:.2f} ({stop_pct:.2f}%)\n"
        f"Target T1: ${target_t1:.2f} (1R)\n"
        f"Target T2: ${target_t2:.2f} (1.5R)\n"
        f"Target T3: Trailing\n"
        f"\n"
        f"Grade: <b>{setup_grade}</b>\n"
        f"Confidence: {confidence:.2f}\n"
        f"Agents: {agents_agreed}/{agents_total} agreed\n"
        f"Regime: {regime}\n"
        f"HTF Trend: {htf_trend}\n"
        f"\n"
        f"Size: {position_size:.0f} shares\n"
        f"Risk: ${risk_dollars:.2f} ({risk_pct:.1%} of equity)"
    )
    return _send(text)


def send_trade_exit_alert(
    symbol: str,
    direction: str,
    entry_price: float,
    exit_price: float,
    pnl: float,
    pnl_pct: float,
    r_multiple: float,
    hold_minutes: int,
    exit_reason: str,
    shares_closed: float,
    shares_remaining: float,
) -> bool:
    pnl_sign = "+" if pnl >= 0 else ""
    status = "WON" if pnl >= 0 else "LOST"

    text = (
        f"<b>OR BOT -- POSITION {'CLOSED' if shares_remaining <= 0 else 'PARTIAL EXIT'}</b>\n"
        f"\n"
        f"Symbol: <b>{symbol}</b>\n"
        f"Direction: {direction}\n"
        f"Entry: ${entry_price:.2f} -> Exit: ${exit_price:.2f}\n"
        f"P&L: <b>{pnl_sign}${pnl:.2f}</b> ({pnl_sign}{pnl_pct:.2f}%)\n"
        f"R-Multiple: {pnl_sign}{r_multiple:.1f}R\n"
        f"Hold Time: {hold_minutes} min\n"
        f"Exit Reason: {exit_reason}\n"
        f"Shares Closed: {shares_closed:.0f}\n"
    )

    if shares_remaining > 0:
        text += f"Remaining: {shares_remaining:.0f} shares (trailing)\n"

    return _send(text)


def send_daily_summary(
    date_str: str,
    total_trades: int,
    wins: int,
    losses: int,
    daily_pnl: float,
    daily_pnl_pct: float,
    best_trade: Optional[Dict[str, Any]] = None,
    worst_trade: Optional[Dict[str, Any]] = None,
    grade_breakdown: Optional[Dict[str, int]] = None,
    setups_skipped: int = 0,
    rolling_stats: Optional[Dict[str, Any]] = None,
    learning_updates: Optional[list] = None,
    equity: float = 0.0,
    mode: str = "PAPER",
) -> bool:
    pnl_sign = "+" if daily_pnl >= 0 else ""
    win_rate = wins / total_trades * 100 if total_trades > 0 else 0

    text = (
        f"<b>OR BOT -- DAILY SUMMARY</b>\n"
        f"Date: {date_str}\n"
        f"\n"
        f"Trades: {total_trades} taken, {wins} won, {losses} lost\n"
        f"Win Rate: {win_rate:.1f}%\n"
        f"Daily P&L: <b>{pnl_sign}${daily_pnl:.2f}</b> ({pnl_sign}{daily_pnl_pct:.2f}%)\n"
    )

    if best_trade:
        text += f"Best: {best_trade.get('symbol', '?')} {best_trade.get('direction', '?')} {pnl_sign}${best_trade.get('pnl', 0):.2f}\n"
    if worst_trade:
        wp = worst_trade.get('pnl', 0)
        text += f"Worst: {worst_trade.get('symbol', '?')} {worst_trade.get('direction', '?')} ${wp:.2f}\n"

    if grade_breakdown:
        grades_str = ", ".join(f"{count}x {g}" for g, count in grade_breakdown.items() if count > 0)
        text += f"\nGrades: {grades_str}\n"
    if setups_skipped > 0:
        text += f"{setups_skipped} setups skipped (F-grade)\n"

    if rolling_stats and rolling_stats.get("trades", 0) > 0:
        rs = rolling_stats
        pf = rs.get("profit_factor", 0)
        pf_str = f"{pf:.1f}" if pf != float("inf") else "INF"
        text += (
            f"\n<b>Rolling (last {rs.get('trades', 20)}):</b>\n"
            f"  Win Rate: {rs.get('win_rate', 0):.1%}\n"
            f"  Avg Winner: {rs.get('avg_winner_r', 0):+.1f}R\n"
            f"  Avg Loser: {rs.get('avg_loser_r', 0):.1f}R\n"
            f"  Profit Factor: {pf_str}\n"
        )

    if learning_updates:
        text += "\n<b>Self-Learning Updates:</b>\n"
        for upd in learning_updates[:5]:
            text += f"  - {upd}\n"

    text += (
        f"\nEquity: ${equity:,.2f}\n"
        f"Mode: {mode}"
    )
    return _send(text)


def send_bot_status(message: str) -> bool:
    text = f"<b>OR BOT -- STATUS</b>\n\n{message}"
    return _send(text)
