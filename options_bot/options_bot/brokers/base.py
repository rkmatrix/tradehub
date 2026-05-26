"""Broker adapter contract + domain types.

These types are the lingua franca between brokers and the rest of the bot.
Strategies, risk, regime, and the engine only ever import from this module —
never from a broker-specific module. That's what lets us swap Alpaca for IBKR
or Tastytrade later by writing a new adapter, not rewriting the strategies.

Why dataclasses + Enums instead of pydantic models here:
- These types are created in hot paths (per quote, per leg). dataclasses are ~5-10x
  faster than pydantic v2 to construct, and we get the validation we need at the
  broker boundary (when parsing SDK responses) rather than on every internal copy.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum


class OptionRight(str, Enum):
    CALL = "call"
    PUT = "put"


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TimeInForce(str, Enum):
    DAY = "day"
    GTC = "gtc"


@dataclass(frozen=True, slots=True)
class OptionContract:
    """A specific option contract. The (underlying, expiry, strike, right) tuple is the key."""
    occ_symbol: str        # e.g. "AAPL250516C00150000" — the broker's identifier
    underlying: str
    expiry: date
    strike: float
    right: OptionRight
    multiplier: int = 100  # standard equity options. LEAPS/mini-options can differ; we'll guard.


@dataclass(frozen=True, slots=True)
class OptionQuote:
    """NBBO snapshot for a single contract."""
    contract: OptionContract
    bid: float
    ask: float
    last: float | None
    bid_size: int
    ask_size: int
    volume: int            # session volume
    open_interest: int
    iv: float | None       # broker-reported IV if available; None means we solve ourselves
    snapshot_ts: datetime

    @property
    def mid(self) -> float:
        # If one side is missing, return the live side; otherwise true midpoint.
        if self.bid <= 0 and self.ask > 0:
            return self.ask
        if self.ask <= 0 and self.bid > 0:
            return self.bid
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        return max(self.ask - self.bid, 0.0)

    @property
    def spread_pct_of_mid(self) -> float:
        m = self.mid
        if m <= 0:
            return float("inf")
        return self.spread / m


@dataclass(slots=True)
class OptionChainSnapshot:
    """All quotes for a symbol at a moment in time, grouped by expiry."""
    underlying: str
    snapshot_ts: datetime
    spot: float            # underlying last/mid
    quotes: list[OptionQuote] = field(default_factory=list)

    def by_expiry(self, expiry: date) -> list[OptionQuote]:
        return [q for q in self.quotes if q.contract.expiry == expiry]

    def expiries(self) -> list[date]:
        return sorted({q.contract.expiry for q in self.quotes})


@dataclass(frozen=True, slots=True)
class OrderLeg:
    """One leg of a (possibly multi-leg) option order."""
    contract: OptionContract
    side: OrderSide
    ratio_qty: int         # contract count *per spread*. Always >= 1.


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """A combo order. For a 4-leg iron condor, len(legs) == 4 and all share an underlying."""
    legs: tuple[OrderLeg, ...]
    spread_qty: int        # number of spreads. Total contracts per leg = ratio_qty * spread_qty.
    limit_price: float     # net debit (positive) or credit (negative) per spread
    time_in_force: TimeInForce = TimeInForce.DAY
    client_order_id: str | None = None

    def is_net_credit(self) -> bool:
        return self.limit_price < 0

    def underlying(self) -> str:
        return self.legs[0].contract.underlying


@dataclass(frozen=True, slots=True)
class OrderResult:
    broker_order_id: str
    status: OrderStatus
    submitted_at: datetime
    filled_price: float | None     # net fill price per spread, if filled
    filled_qty: int                # number of spreads filled
    raw: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Position:
    """An open option position. For a multi-leg position the engine groups legs by broker_order_id."""
    contract: OptionContract
    qty: int                       # signed: positive=long, negative=short
    avg_entry_price: float
    current_mark: float
    unrealized_pnl: float


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    equity: float
    buying_power: float
    cash: float
    snapshot_ts: datetime


@dataclass(frozen=True, slots=True)
class EquityBar:
    """Daily equity bar. We need history for ADX/EMA/RV in the regime detector."""
    symbol: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int


class BrokerAdapter(ABC):
    """Abstract broker contract. Implementations live in /brokers/<name>.py.

    Every method that could route an order goes through `place_order`. Implementations
    MUST validate they're pointed at a paper/sandbox endpoint before sending anything
    (see `assert_paper_only` in options_bot.settings). The base class enforces nothing —
    it's a documentation contract — but adapters must self-enforce.
    """

    name: str

    @abstractmethod
    async def get_account(self) -> AccountSnapshot:
        ...

    @abstractmethod
    async def get_positions(self) -> list[Position]:
        ...

    @abstractmethod
    async def get_equity_bars(self, symbol: str, lookback_days: int) -> list[EquityBar]:
        """Daily bars for the underlying. Used by the regime detector."""

    @abstractmethod
    async def get_chain(self, symbol: str, expiry_min: date, expiry_max: date) -> OptionChainSnapshot:
        """Option chain snapshot, filtered to expirations within [expiry_min, expiry_max] inclusive."""

    @abstractmethod
    async def get_quotes(self, contracts: Sequence[OptionContract]) -> list[OptionQuote]:
        """Fresh quotes for specific contracts (e.g. for an open position's legs)."""

    @abstractmethod
    async def place_order(self, request: OrderRequest) -> OrderResult:
        """Place a (possibly multi-leg) combo order. MUST refuse if not on a paper endpoint."""

    @abstractmethod
    async def cancel_order(self, broker_order_id: str) -> None:
        ...

    @abstractmethod
    async def get_order(self, broker_order_id: str) -> OrderResult:
        ...
