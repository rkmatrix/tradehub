"""Pre-trade gates.

Every order must pass these before the executor will route it. They're pure functions
that take the order's inputs and return PASS or a list of reasons it failed. The
executor turns failures into a "skip" decision and persists the reason to the log.

These are non-bypassable — tests pass *different limits* to assert behavior, they don't
turn checks off.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from options_bot.brokers.base import OptionQuote, OrderLeg


@dataclass(frozen=True, slots=True)
class GateResult:
    passed: bool
    failed_reasons: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def ok(cls) -> GateResult:
        return cls(passed=True, failed_reasons=())

    @classmethod
    def fail(cls, *reasons: str) -> GateResult:
        return cls(passed=False, failed_reasons=tuple(reasons))

    def merge(self, other: GateResult) -> GateResult:
        if self.passed and other.passed:
            return GateResult.ok()
        return GateResult(
            passed=False,
            failed_reasons=self.failed_reasons + other.failed_reasons,
        )


@dataclass(frozen=True, slots=True)
class LiquidityLimits:
    min_open_interest: int
    min_daily_volume: int
    max_bid_ask_spread_pct_of_mid: float


def check_leg_liquidity(quote: OptionQuote, limits: LiquidityLimits) -> GateResult:
    """Single-leg liquidity gate. Reject if OI/volume/spread fail the published thresholds.

    Why each gate matters:
    - OI < 500: thin contracts mean wide effective spreads and bad fills on exit
    - daily volume < 100: stale quotes; broker may show NBBO but no one is actually
      trading there
    - spread > 5% of mid: round-trip costs eat the edge; especially fatal for
      premium-selling where the trade premise is collecting ~$1-2 of credit
    """
    reasons: list[str] = []
    if quote.open_interest < limits.min_open_interest:
        reasons.append(
            f"leg {quote.contract.occ_symbol}: OI {quote.open_interest} < {limits.min_open_interest}"
        )
    if quote.volume < limits.min_daily_volume:
        reasons.append(
            f"leg {quote.contract.occ_symbol}: volume {quote.volume} < {limits.min_daily_volume}"
        )
    if quote.spread_pct_of_mid > limits.max_bid_ask_spread_pct_of_mid:
        reasons.append(
            f"leg {quote.contract.occ_symbol}: spread {quote.spread_pct_of_mid:.1%} "
            f"> {limits.max_bid_ask_spread_pct_of_mid:.1%}"
        )
    return GateResult.fail(*reasons) if reasons else GateResult.ok()


def check_combo_liquidity(
    legs: Sequence[OrderLeg],
    quotes_by_occ: dict[str, OptionQuote],
    limits: LiquidityLimits,
) -> GateResult:
    """Apply leg liquidity gates to every leg of a multi-leg order."""
    result = GateResult.ok()
    for leg in legs:
        q = quotes_by_occ.get(leg.contract.occ_symbol)
        if q is None:
            result = result.merge(GateResult.fail(f"no quote for {leg.contract.occ_symbol}"))
            continue
        result = result.merge(check_leg_liquidity(q, limits))
    return result


def check_per_trade_max_loss(
    max_loss_dollars: float,
    equity: float,
    max_pct: float,
) -> GateResult:
    """Refuse if a single trade's defined max loss exceeds `max_pct` of equity.

    Note this only works for *defined-risk* strategies. Undefined-risk strategies
    (naked short calls, etc.) are refused upstream — they have no max_loss to plug in.
    """
    if equity <= 0:
        return GateResult.fail("equity is <= 0; cannot size trades")
    cap = equity * max_pct
    if max_loss_dollars > cap:
        return GateResult.fail(
            f"trade max loss ${max_loss_dollars:,.0f} exceeds cap ${cap:,.0f} "
            f"({max_pct:.1%} of ${equity:,.0f} equity)"
        )
    return GateResult.ok()


def check_concentration(
    *,
    bucket_name: str,
    new_capital_at_risk: float,
    existing_bucket_exposure: float,
    equity: float,
    max_pct: float,
) -> GateResult:
    """Generic concentration check — used for both per-strategy and per-symbol limits."""
    if equity <= 0:
        return GateResult.fail("equity is <= 0; cannot size trades")
    cap = equity * max_pct
    total = new_capital_at_risk + existing_bucket_exposure
    if total > cap:
        return GateResult.fail(
            f"{bucket_name}: ${total:,.0f} exposure exceeds cap ${cap:,.0f} "
            f"(existing ${existing_bucket_exposure:,.0f} + new ${new_capital_at_risk:,.0f})"
        )
    return GateResult.ok()
