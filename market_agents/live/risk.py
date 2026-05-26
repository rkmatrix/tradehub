"""Risk kill-switch.

Halts an agent's NEW entries if its 7-day realized P&L is worse than -max_loss_pct of
allocated capital. Exits are always allowed (so a halt never traps you in a position).

Halt state is computed live from journal fills — no extra "halted" flag to manage.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

from .journal import _conn


def realized_pnl_window(agent: str, days: int = 7) -> float:
    """Realized P&L from FIFO-matched fills whose CLOSING leg falls within the last `days`."""
    cutoff = datetime.utcnow() - timedelta(days=days)
    with _conn() as c:
        rows = c.execute(
            "SELECT ts, side, filled_qty, avg_price FROM fills "
            "WHERE agent=? AND (status LIKE '%FILLED%' OR status LIKE '%filled%') "
            "ORDER BY id ASC",
            (agent,),
        ).fetchall()

    lots = deque()
    realized = 0.0
    for ts, side, qty, price in rows:
        qty = float(qty or 0); price = float(price or 0)
        if qty <= 0 or price <= 0:
            continue
        ts_dt = datetime.fromisoformat(ts)
        side_s = side.upper()
        if "BUY" in side_s:
            lots.append([qty, price])
        elif "SELL" in side_s:
            sell_qty = qty
            while sell_qty > 1e-9 and lots:
                lot_qty, lot_cost = lots[0]
                take = min(lot_qty, sell_qty)
                pnl = (price - lot_cost) * take
                if ts_dt >= cutoff:
                    realized += pnl
                lot_qty -= take
                sell_qty -= take
                if lot_qty < 1e-9:
                    lots.popleft()
                else:
                    lots[0][0] = lot_qty
    return realized


def check_halt(agent_name: str, allocated_capital: float,
               max_loss_pct: float = 0.05, days: int = 7) -> tuple[bool, str]:
    """Returns (halted, reason). Halt fires on -5% of allocated capital realized in last 7 days."""
    pnl = realized_pnl_window(agent_name, days)
    threshold = -max_loss_pct * allocated_capital
    if pnl < threshold:
        reason = (f"{days}d realized P&L ${pnl:+,.2f} breached "
                  f"${threshold:+,.2f} ({max_loss_pct:.0%} of ${allocated_capital:,.0f} allocated)")
        return True, reason
    return False, ""
