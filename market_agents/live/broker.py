"""Alpaca paper-trading client wrapper. No python-dotenv dependency."""
from __future__ import annotations

import os
from pathlib import Path

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import MarketOrderRequest

ENV_PATH = Path(__file__).parent.parent / ".env"


def _load_env():
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env()


def get_trading_client() -> TradingClient:
    return TradingClient(
        api_key=os.environ["APCA_API_KEY_ID"],
        secret_key=os.environ["APCA_API_SECRET_KEY"],
        paper=True,
    )


def is_market_open(client: TradingClient | None = None) -> bool:
    client = client or get_trading_client()
    return client.get_clock().is_open


def get_position_qty(client: TradingClient, symbol: str) -> float:
    try:
        pos = client.get_open_position(symbol)
        return float(pos.qty)
    except Exception:
        return 0.0


def get_account_equity(client: TradingClient) -> float:
    return float(client.get_account().equity)


def get_account_cash(client: TradingClient) -> float:
    return float(client.get_account().cash)


def submit_market_order(
    client: TradingClient,
    symbol: str,
    qty: float,
    side: OrderSide,
    tif: TimeInForce = TimeInForce.DAY,
):
    req = MarketOrderRequest(
        symbol=symbol,
        qty=str(qty),  # Alpaca expects string for fractional shares
        side=side,
        time_in_force=tif,
    )
    return client.submit_order(req)


def close_position(client: TradingClient, symbol: str):
    """Force-close any open position in symbol."""
    try:
        return client.close_position(symbol)
    except Exception:
        return None


__all__ = [
    "get_trading_client",
    "is_market_open",
    "get_position_qty",
    "get_account_equity",
    "get_account_cash",
    "submit_market_order",
    "close_position",
    "OrderSide",
    "TimeInForce",
]
