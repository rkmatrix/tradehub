"""Strategy interface — what every strategy implements.

A strategy is responsible for two things:
1. SCAN: given a regime snapshot + chain snapshot, decide if and how to enter.
2. MANAGE: given an open position with up-to-date quotes, decide if it should be exited.

Strategies do NOT place orders themselves and do NOT size positions. They produce a
StrategyProposal (legs, credit/debit, max loss, conviction, rationale) which the engine
runs through risk checks, sizes via the risk layer, and routes through the executor.

This separation is what lets us unit-test strategies without a broker.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field

from options_bot.brokers.base import OptionChainSnapshot, OptionQuote, OrderLeg, Position
from options_bot.regime.detector import RegimeSnapshot


@dataclass(frozen=True, slots=True)
class StrategyProposal:
    """A scan result: a fully-specified spread the engine should consider."""
    strategy_name: str
    symbol: str
    legs: tuple[OrderLeg, ...]
    net_credit_or_debit: float           # positive = credit received, negative = debit paid (per spread)
    max_loss_per_spread: float           # dollars per spread (positive)
    max_profit_per_spread: float         # dollars per spread (positive)
    entry_greeks: dict[str, float]       # net per-spread Greeks at entry; dollars where applicable
    conviction: float                    # 0..1
    rationale: str                       # human-readable; surfaced in logs and notifier
    leg_quotes: tuple[OptionQuote, ...] = field(default_factory=tuple)  # quotes used to build the proposal


@dataclass(frozen=True, slots=True)
class ManagedPositionGroup:
    """Engine groups Position rows that belong to the same opened trade (by broker_order_id
    or by matching strategy + entry timestamp) and hands the group to manage()."""
    strategy_name: str
    symbol: str
    trade_id: int
    legs: tuple[Position, ...]
    opened_credit_or_debit: float        # what we received/paid at entry
    max_loss_per_spread: float
    max_profit_per_spread: float
    days_open: int


@dataclass(frozen=True, slots=True)
class ExitDecision:
    """Outcome of manage() — None or this. Reason is logged verbatim."""
    close: bool
    reason: str                          # "profit_take_50pct" | "stop_loss_200pct" | "time_stop_21dte" | ...


class Strategy(ABC):
    """Base class for all strategies. Implementations live under /strategies/<family>/<name>.py."""

    name: str

    @abstractmethod
    def scan(
        self,
        *,
        symbol: str,
        regime: RegimeSnapshot,
        chain: OptionChainSnapshot,
        risk_free_rate: float,
    ) -> StrategyProposal | None:
        """Examine the chain and decide whether to propose a trade.

        Returning None means "no trade now" — the engine logs the skip with regime + reason.
        """

    @abstractmethod
    def manage(
        self,
        *,
        group: ManagedPositionGroup,
        current_quotes: Sequence[OptionQuote],
    ) -> ExitDecision | None:
        """Decide whether to close the position. Return None to hold."""

    @staticmethod
    def current_net_value_per_spread(
        opened_credit_or_debit: float, current_quotes: Sequence[OptionQuote], legs: Sequence[Position]
    ) -> float:
        """Compute the current per-spread debit to close (positive means it costs us to close).

        For a credit strategy: we received `opened_credit_or_debit` at entry; closing costs
        sum of (long_legs_mid - short_legs_mid). P&L per spread = opened_credit - current_cost_to_close.
        For a debit strategy: we paid -opened_credit_or_debit at entry; current value to close = sum of
        (long_legs_mid - short_legs_mid). P&L per spread = current_value - paid.
        """
        # Build lookup quote-by-occ for fast lookup
        q_by_occ = {q.contract.occ_symbol: q for q in current_quotes}
        net = 0.0
        for leg in legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                continue
            mid = q.mid
            # Long leg (qty > 0): closing means selling at bid (~mid), so we receive mid
            # Short leg (qty < 0): closing means buying at ask (~mid), so we pay mid
            sign = 1.0 if leg.qty > 0 else -1.0
            net += sign * mid
        return net
