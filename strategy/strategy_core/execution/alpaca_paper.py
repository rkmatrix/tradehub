"""Alpaca paper-trading broker adapter.

Thin wrapper around `alpaca-py`'s `TradingClient` configured for the paper endpoint.

Credentials are loaded from env vars in this priority order:
  1. `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` — Alpaca's canonical names (matches
     their SDK quickstart and most existing .env files).
  2. `ALPACA_API_KEY`   / `ALPACA_API_SECRET`   — our internal alias.

`APCA_API_BASE_URL` is honored if set; otherwise we default to the paper endpoint.
**Safety**: if `APCA_API_BASE_URL` does not contain "paper", we refuse to construct
the broker in v1 (live-capital paths are gated behind `eligibility.json`, not env
config).

If neither credential pair is present, `AlpacaConfig.from_env()` returns `None`
and the runner falls back to simulated-drift mode.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PAPER_BASE_URL = "https://paper-api.alpaca.markets"


@dataclass
class AlpacaConfig:
    api_key: str
    api_secret: str
    base_url: str = PAPER_BASE_URL
    paper: bool = True  # always paper in v1; live capital is gated behind eligibility.json

    @classmethod
    def from_env(cls) -> "AlpacaConfig | None":
        k = (
            os.environ.get("APCA_API_KEY_ID")
            or os.environ.get("ALPACA_API_KEY")
        )
        s = (
            os.environ.get("APCA_API_SECRET_KEY")
            or os.environ.get("ALPACA_API_SECRET")
        )
        if not k or not s:
            return None
        base_url = os.environ.get("APCA_API_BASE_URL", PAPER_BASE_URL)
        if "paper" not in base_url.lower():
            raise RuntimeError(
                f"Refusing to construct AlpacaConfig: APCA_API_BASE_URL={base_url!r} "
                "does not contain 'paper'. v1 only supports paper trading; live capital "
                "is gated behind eligibility.json and requires explicit code path."
            )
        return cls(api_key=k, api_secret=s, base_url=base_url, paper=True)


class AlpacaPaperBroker:
    """Read/write adapter over alpaca-py for paper trading."""

    def __init__(self, config: AlpacaConfig, *, client: Any | None = None):
        self._config = config
        if client is not None:
            self.client = client  # test injection
        else:
            from alpaca.trading.client import TradingClient
            self.client = TradingClient(
                config.api_key,
                config.api_secret,
                paper=config.paper,
                url_override=config.base_url if config.base_url != PAPER_BASE_URL else None,
            )

    def get_account(self) -> dict:
        a = self.client.get_account()
        return {
            "cash": float(a.cash),
            "equity": float(a.equity),
            "buying_power": float(a.buying_power),
            "portfolio_value": float(getattr(a, "portfolio_value", a.equity)),
        }

    def get_positions(self) -> dict[str, float]:
        return {p.symbol: float(p.qty) for p in self.client.get_all_positions()}

    def submit_order(self, symbol: str, qty: float, side: str = "auto") -> dict:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        if qty == 0:
            return {"skipped": True, "reason": "zero_qty"}
        if side == "auto":
            order_side = OrderSide.BUY if qty > 0 else OrderSide.SELL
        else:
            order_side = OrderSide.BUY if side.lower() == "buy" else OrderSide.SELL
        req = MarketOrderRequest(
            symbol=symbol,
            qty=abs(qty),
            side=order_side,
            time_in_force=TimeInForce.DAY,
        )
        order = self.client.submit_order(req)
        return {
            "id": str(getattr(order, "id", "")),
            "symbol": symbol,
            "qty": qty,
            "status": str(getattr(order, "status", "")),
        }

    def close_all_positions(self) -> None:
        self.client.close_all_positions(cancel_orders=True)
