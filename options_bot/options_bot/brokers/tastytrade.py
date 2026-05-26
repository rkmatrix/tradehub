"""Tastytrade adapter — skeleton.

Intentionally not implemented in this phase. Tastytrade has a sandbox
(api.cert.tastyworks.com) — the adapter must refuse anything else.

To implement later:
- Use the official `tastytrade` Python SDK or call REST directly with httpx.
- Tastytrade has first-class options support (it's their focus), so chain/quote
  endpoints are clean. Combo orders go through the "complex order" endpoint.
- Reject anything pointed at the live host (api.tastyworks.com).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from options_bot.brokers.base import (
    AccountSnapshot,
    BrokerAdapter,
    EquityBar,
    OptionChainSnapshot,
    OptionContract,
    OptionQuote,
    OrderRequest,
    OrderResult,
    Position,
)


class TastytradeBroker(BrokerAdapter):
    name = "tastytrade-sandbox"

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise NotImplementedError(
            "Tastytrade adapter is a skeleton in this phase. "
            "Implement against the cert (sandbox) endpoint api.cert.tastyworks.com only; "
            "reject any attempt to connect to api.tastyworks.com."
        )

    async def get_account(self) -> AccountSnapshot:
        raise NotImplementedError

    async def get_positions(self) -> list[Position]:
        raise NotImplementedError

    async def get_equity_bars(self, symbol: str, lookback_days: int) -> list[EquityBar]:
        raise NotImplementedError

    async def get_chain(self, symbol: str, expiry_min: date, expiry_max: date) -> OptionChainSnapshot:
        raise NotImplementedError

    async def get_quotes(self, contracts: Sequence[OptionContract]) -> list[OptionQuote]:
        raise NotImplementedError

    async def place_order(self, request: OrderRequest) -> OrderResult:
        raise NotImplementedError

    async def cancel_order(self, broker_order_id: str) -> None:
        raise NotImplementedError

    async def get_order(self, broker_order_id: str) -> OrderResult:
        raise NotImplementedError
