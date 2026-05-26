"""Alpaca options API helpers — chain fetch, OCC symbol math, order submit."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import OptionChainRequest
from alpaca.trading.enums import OrderSide, OrderType, TimeInForce
from alpaca.trading.requests import LimitOrderRequest

# Reuse .env loader from broker
from .broker import _load_env  # noqa: F401  (side effect: loads env)


def get_option_data_client() -> OptionHistoricalDataClient:
    return OptionHistoricalDataClient(
        api_key=os.environ["APCA_API_KEY_ID"],
        secret_key=os.environ["APCA_API_SECRET_KEY"],
    )


def next_friday(today: datetime | None = None) -> datetime:
    """First Friday strictly after `today`. If today IS Friday, returns next Friday (7d ahead)."""
    today = today or datetime.now()
    days_ahead = (4 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (today + timedelta(days=days_ahead)).replace(hour=16, minute=0, second=0, microsecond=0)


def upcoming_friday(today: datetime | None = None) -> datetime:
    """Friday of the current trading week (this Friday if today is Mon-Thu)."""
    today = today or datetime.now()
    days_ahead = (4 - today.weekday()) % 7
    return (today + timedelta(days=days_ahead)).replace(hour=16, minute=0, second=0, microsecond=0)


def parse_occ(sym: str) -> tuple[str, datetime, str, float]:
    """Parse OCC symbol e.g. AAPL250131P00190000 -> (AAPL, datetime(2025,1,31), 'P', 190.0)."""
    m = re.match(r"^([A-Z]+)(\d{6})([CP])(\d{8})$", sym)
    if not m:
        raise ValueError(f"Not a valid OCC symbol: {sym}")
    und, yymmdd, opt_type, strike_str = m.groups()
    expiry = datetime.strptime(yymmdd, "%y%m%d")
    strike = int(strike_str) / 1000
    return und, expiry, opt_type, strike


def fetch_chain(underlying: str, expiry: datetime) -> dict:
    """Returns dict {OCC_symbol: snapshot} filtered to the given expiry date."""
    client = get_option_data_client()
    req = OptionChainRequest(
        underlying_symbol=underlying,
        expiration_date=expiry.date(),
    )
    return client.get_option_chain(req)


def _bs_delta(opt_type: str, S: float, K: float, T: float, sigma: float, r: float = 0.045) -> float:
    """Black-Scholes delta as fallback when chain doesn't provide greeks."""
    from math import log, sqrt
    from scipy.stats import norm
    if T <= 0 or sigma <= 0:
        return 0.0
    d1 = (log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * sqrt(T))
    if opt_type == "C":
        return norm.cdf(d1)
    return norm.cdf(d1) - 1.0  # put delta is negative


def pick_target_delta_strike(
    chain: dict, opt_type: str, spot: float, target_abs_delta: float,
    expiry: datetime, sigma_fallback: float,
) -> tuple[str | None, dict | None]:
    """From chain dict, return (OCC_symbol, info) closest to |delta|=target_abs_delta.
       info contains: strike, delta, bid, ask, mid, iv, snapshot."""
    candidates = []
    T = max((expiry - datetime.now()).total_seconds() / (365 * 86400), 1e-4)
    for sym, snap in chain.items():
        try:
            _, _, t, K = parse_occ(sym)
        except Exception:
            continue
        if t != opt_type:
            continue
        # Try real greeks
        delta = None
        try:
            if getattr(snap, "greeks", None) and snap.greeks.delta is not None:
                delta = abs(float(snap.greeks.delta))
        except Exception:
            pass
        if delta is None:
            delta = abs(_bs_delta(opt_type, spot, K, T, sigma_fallback))
        bid = ask = mid = 0.0
        try:
            q = snap.latest_quote
            if q:
                bid = float(q.bid_price or 0)
                ask = float(q.ask_price or 0)
                mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else max(bid, ask)
        except Exception:
            pass
        iv = None
        try:
            iv = float(snap.implied_volatility) if getattr(snap, "implied_volatility", None) else None
        except Exception:
            pass
        candidates.append({
            "sym": sym, "strike": K, "delta": delta,
            "bid": bid, "ask": ask, "mid": mid, "iv": iv, "snapshot": snap,
        })
    if not candidates:
        return None, None
    candidates.sort(key=lambda c: abs(c["delta"] - target_abs_delta))
    best = candidates[0]
    return best["sym"], best


def submit_option_limit_order(
    client, occ_symbol: str, qty: int, side: OrderSide, limit_price: float,
    tif: TimeInForce = TimeInForce.DAY,
):
    req = LimitOrderRequest(
        symbol=occ_symbol,
        qty=str(qty),
        side=side,
        time_in_force=tif,
        limit_price=round(max(limit_price, 0.01), 2),
        type=OrderType.LIMIT,
    )
    return client.submit_order(req)


def get_underlying_stock_qty(client, underlying: str) -> float:
    """Stock position quantity for the underlying (not the option)."""
    try:
        pos = client.get_open_position(underlying)
        return float(pos.qty)
    except Exception:
        return 0.0
