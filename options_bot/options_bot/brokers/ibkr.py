"""Interactive Brokers adapter — skeleton.

Intentionally not implemented in this phase. Exists to prove the BrokerAdapter
contract is broker-agnostic and to give a clear extension point.

To implement later:
- Use ib_insync (sync, wraps the IB API event loop) and wrap in asyncio.to_thread,
  OR use ib-async (community async port).
- IB returns contracts via reqContractDetails / Option contract objects; you'll need
  a translator between IB's Contract and our OptionContract.
- IB multi-leg orders are "Bag" contracts (combo legs). Validate paper paper-paper:
  the demo gateway port is 7497, live is 7496 — this adapter must refuse 7496.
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


class IBKRBroker(BrokerAdapter):
    name = "ibkr-paper"

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise NotImplementedError(
            "IBKR adapter is a skeleton in this phase. "
            "Implement against ib_insync/ib-async, connect to TWS/Gateway paper port 7497, "
            "and reject any attempt to connect to live port 7496."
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
