"""
Metrics Collector — pulls live state from Alpaca paper account and the bot log.

Designed to be cheap (cached snapshots) and to degrade gracefully when Alpaca
or the log file is unavailable.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import alpaca_trade_api as tradeapi

from tools.env_loader import ensure_env_loaded

from dashboard.log_parser import (
    extract_equity_curve,
    extract_latest_equity,
    extract_latest_regime,
    extract_latest_threshold,
    extract_signals,
    tail_log,
    tally_skip_reasons,
)

logger = logging.getLogger(__name__)

_LOG_FILE = Path("data/logs/phase26_realtime_live.log")


class MetricsCollector:
    """Collects metrics from Alpaca account and bot log file."""

    def __init__(self) -> None:
        ensure_env_loaded()
        self.api_key = os.getenv("APCA_API_KEY_ID")
        self.api_secret = os.getenv("APCA_API_SECRET_KEY")
        self.base_url = os.getenv("APCA_API_BASE_URL", "https://paper-api.alpaca.markets")
        self.client: Optional[tradeapi.REST] = None
        if self.api_key and self.api_secret:
            try:
                self.client = tradeapi.REST(self.api_key, self.api_secret, self.base_url)
            except Exception:
                logger.exception("Failed to initialise Alpaca REST client")
        # Tiny in-process cache so the cards can refresh aggressively without
        # hammering Alpaca.
        self._cache_lock = threading.Lock()
        self._cache: Dict[str, Any] = {}
        self._cache_ttl: Dict[str, float] = {
            "account": 1.5,
            "positions": 1.5,
            "orders_today": 2.0,
            "history_today": 30.0,
        }

    # ----- caching helpers -------------------------------------------------

    def _cached(self, key: str, fetcher):
        ttl = self._cache_ttl.get(key, 1.0)
        now = time.time()
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry and now - entry[0] < ttl:
                return entry[1]
        try:
            value = fetcher()
        except Exception:
            logger.exception("MetricsCollector fetch failed: %s", key)
            return None
        with self._cache_lock:
            self._cache[key] = (now, value)
        return value

    # ----- Alpaca pulls ----------------------------------------------------

    def _account(self):
        if not self.client:
            return None
        return self._cached("account", self.client.get_account)

    def _positions(self):
        if not self.client:
            return []
        out = self._cached("positions", lambda: list(self.client.list_positions()))
        return out or []

    def _orders_today(self):
        if not self.client:
            return []

        def fetch():
            today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            return list(
                self.client.list_orders(status="all", after=today.isoformat(), limit=500, nested=True)
            )

        out = self._cached("orders_today", fetch)
        return out or []

    def _portfolio_history_today(self):
        if not self.client:
            return None

        def fetch():
            return self.client.get_portfolio_history(period="1D", timeframe="1Min")

        return self._cached("history_today", fetch)

    # ----- public surfaces -------------------------------------------------

    def get_current_metrics(self) -> Dict[str, Any]:
        """Compose the master KPI payload."""
        account = self._account()
        positions = self._positions()
        orders = self._orders_today()

        equity = _float(account, "equity")
        buying_power = _float(account, "buying_power")
        cash = _float(account, "cash")
        portfolio_value = _float(account, "portfolio_value")
        last_equity = _float(account, "last_equity")  # equity at previous close

        unrealized = sum(_float(p, "unrealized_pl") for p in positions)
        market_value = sum(abs(_float(p, "market_value")) for p in positions)

        # Daily P&L preference: portfolio history first, then last_equity diff.
        daily_pnl = None
        daily_pnl_pct = None
        history = self._portfolio_history_today()
        if history is not None:
            try:
                eq_series = history.equity
                if eq_series:
                    start = next((x for x in eq_series if x is not None), None)
                    end = next((x for x in reversed(eq_series) if x is not None), None)
                    if start and end:
                        daily_pnl = float(end) - float(start)
                        daily_pnl_pct = (daily_pnl / float(start)) if start else 0.0
            except Exception:
                logger.exception("Portfolio history parse failed")
        if daily_pnl is None and last_equity:
            daily_pnl = equity - last_equity
            daily_pnl_pct = (daily_pnl / last_equity) if last_equity else 0.0

        # Realised PnL today from filled orders (paper). Best-effort.
        realized_today = 0.0
        win_count = 0
        loss_count = 0
        trade_count = 0
        for o in orders:
            if getattr(o, "status", "") != "filled":
                continue
            trade_count += 1
            pnl = _order_realized_pnl(o)
            if pnl is None:
                continue
            realized_today += pnl
            if pnl > 0:
                win_count += 1
            elif pnl < 0:
                loss_count += 1
        win_rate = (win_count / max(1, win_count + loss_count)) if (win_count + loss_count) else 0.0

        # Drawdown today: peak-to-trough on portfolio history if available.
        max_dd = 0.0
        try:
            if history is not None and history.equity:
                peak = -1.0
                for x in history.equity:
                    if x is None:
                        continue
                    if x > peak:
                        peak = x
                    if peak > 0:
                        dd = (peak - x) / peak
                        if dd > max_dd:
                            max_dd = dd
        except Exception:
            pass

        return {
            "equity": equity,
            "last_equity": last_equity,
            "buying_power": buying_power,
            "cash": cash,
            "portfolio_value": portfolio_value,
            "market_value": market_value,
            "open_positions": len(positions),
            "unrealized_pnl": unrealized,
            "realized_pnl_today": realized_today,
            "total_pnl": unrealized + realized_today,
            "daily_pnl": daily_pnl or 0.0,
            "daily_pnl_pct": daily_pnl_pct or 0.0,
            "win_rate": win_rate,
            "wins_today": win_count,
            "losses_today": loss_count,
            "trades_today": trade_count,
            "max_drawdown": max_dd,
            "timestamp": datetime.now().isoformat(),
        }

    def get_positions(self) -> List[Dict[str, Any]]:
        positions = self._positions()
        return [
            {
                "symbol": p.symbol,
                "qty": _float(p, "qty"),
                "side": getattr(p, "side", None),
                "avg_entry_price": _float(p, "avg_entry_price"),
                "current_price": _float(p, "current_price"),
                "market_value": _float(p, "market_value"),
                "cost_basis": _float(p, "cost_basis"),
                "unrealized_pnl": _float(p, "unrealized_pl"),
                "unrealized_pnl_pct": _float(p, "unrealized_plpc"),
                "change_today": _float(p, "change_today"),
            }
            for p in positions
        ]

    def get_orders_today(self) -> List[Dict[str, Any]]:
        out = []
        for o in self._orders_today():
            out.append(
                {
                    "id": getattr(o, "id", None),
                    "client_order_id": getattr(o, "client_order_id", None),
                    "symbol": getattr(o, "symbol", None),
                    "side": getattr(o, "side", None),
                    "qty": _float(o, "qty"),
                    "filled_qty": _float(o, "filled_qty"),
                    "type": getattr(o, "type", None),
                    "status": getattr(o, "status", None),
                    "limit_price": _float(o, "limit_price"),
                    "stop_price": _float(o, "stop_price"),
                    "filled_avg_price": _float(o, "filled_avg_price"),
                    "submitted_at": _iso(getattr(o, "submitted_at", None)),
                    "filled_at": _iso(getattr(o, "filled_at", None)),
                    "extended_hours": getattr(o, "extended_hours", None),
                    "pnl": _order_realized_pnl(o),
                }
            )
        out.sort(key=lambda x: x.get("submitted_at") or "", reverse=True)
        return out

    def get_market_clock(self) -> Dict[str, Any]:
        if not self.client:
            return {"is_open": False, "session": "unknown"}
        try:
            clock = self._cached("clock", self.client.get_clock)
            if clock is None:
                return {"is_open": False, "session": "unknown"}
            return {
                "is_open": bool(clock.is_open),
                "next_open": _iso(getattr(clock, "next_open", None)),
                "next_close": _iso(getattr(clock, "next_close", None)),
                "timestamp": _iso(getattr(clock, "timestamp", None)),
                "session": _session_label(clock),
            }
        except Exception:
            logger.exception("Failed to fetch market clock")
            return {"is_open": False, "session": "unknown"}

    def get_calendar(self, days: int = 7) -> List[Dict[str, Any]]:
        if not self.client:
            return []
        try:
            start = datetime.now().date()
            end = start + timedelta(days=days)
            cal = self.client.get_calendar(start=start.isoformat(), end=end.isoformat())
            return [
                {
                    "date": str(c.date),
                    "open": str(c.open),
                    "close": str(c.close),
                    "session_open": str(getattr(c, "session_open", "")),
                    "session_close": str(getattr(c, "session_close", "")),
                }
                for c in cal
            ]
        except Exception:
            logger.exception("Failed to fetch market calendar")
            return []

    # ----- log-derived signals --------------------------------------------

    def get_live_signals(self) -> Dict[str, Any]:
        lines = tail_log(_LOG_FILE, n=2000)
        signals = extract_signals(lines)
        threshold = extract_latest_threshold(lines)
        regime = extract_latest_regime(lines)
        for sym, payload in signals.items():
            f = payload.get("fused")
            if threshold is not None and f is not None:
                payload["above_threshold"] = bool(f >= threshold)
                payload["threshold"] = threshold
                payload["distance_pct"] = (f - threshold) / threshold if threshold else 0.0
            else:
                payload["above_threshold"] = None
                payload["threshold"] = threshold
                payload["distance_pct"] = None
        return {
            "symbols": list(signals.values()),
            "threshold": threshold,
            "regime": regime,
            "timestamp": datetime.now().isoformat(),
        }

    def get_skip_reasons(self) -> Dict[str, int]:
        return tally_skip_reasons(_LOG_FILE)

    def get_equity_curve(self, hours: int = 24) -> List[Dict[str, Any]]:
        """Best equity series we can produce: portfolio history > log scan > heartbeat."""
        # Try Alpaca portfolio history first.
        try:
            if self.client:
                hist = self.client.get_portfolio_history(period=f"1D", timeframe="1Min")
                if hist and hist.equity and hist.timestamp:
                    out = []
                    for ts, eq in zip(hist.timestamp, hist.equity):
                        if ts is None or eq is None:
                            continue
                        out.append({"ts": int(ts), "equity": float(eq)})
                    if out:
                        return out
        except Exception:
            logger.exception("Portfolio history fetch failed; falling back to log scan")

        # Fall back to scanning the log file.
        return extract_equity_curve(_LOG_FILE, hours=hours)


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _float(obj, attr: str) -> float:
    if obj is None:
        return 0.0
    val = getattr(obj, attr, None) if not isinstance(obj, dict) else obj.get(attr)
    if val is None or val == "":
        return 0.0
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return value.isoformat()
    except Exception:
        return str(value)


def _session_label(clock) -> str:
    try:
        if clock.is_open:
            return "RTH"
        now = getattr(clock, "timestamp", None)
        nxt = getattr(clock, "next_open", None)
        if now and nxt:
            # If next open is later today, we're either pre or after.
            try:
                now_dt = now if isinstance(now, datetime) else datetime.fromisoformat(str(now))
                nxt_dt = nxt if isinstance(nxt, datetime) else datetime.fromisoformat(str(nxt))
                if nxt_dt.date() == now_dt.date():
                    return "PRE"
                return "POST"
            except Exception:
                return "CLOSED"
    except Exception:
        pass
    return "CLOSED"


def _order_realized_pnl(order) -> Optional[float]:
    """Best-effort realised PnL extractor. Alpaca orders don't carry PnL directly;
    we approximate using filled_avg_price * filled_qty * sign vs the order's
    `legs` if present. For simple paper trading we return None when unknown.
    """
    try:
        legs = getattr(order, "legs", None) or []
        if legs:
            pnl = 0.0
            for leg in legs:
                lp = _float(leg, "filled_avg_price")
                lq = _float(leg, "filled_qty")
                side = (getattr(leg, "side", "") or "").lower()
                if side == "sell":
                    pnl += lp * lq
                else:
                    pnl -= lp * lq
            return pnl
    except Exception:
        return None
    return None
