"""Shared helpers for strategy implementations.

Strike picking by delta, expiry picking by DTE window, and price aggregation across legs.
Pure functions — no broker, no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from options_bot.brokers.base import OptionChainSnapshot, OptionQuote, OptionRight
from options_bot.data.greeks import bs_greeks, year_fraction_to_expiry


@dataclass(frozen=True, slots=True)
class StrikePick:
    quote: OptionQuote
    delta: float
    price: float


def select_expiry_in_dte_window(
    chain: OptionChainSnapshot,
    dte_min: int,
    dte_max: int,
    today: date | None = None,
) -> date | None:
    """Pick the *first* expiry whose DTE falls in [dte_min, dte_max]. Returns None if none qualify.

    "First" = soonest expiry that meets the window. For premium-selling that means we
    favor 30 DTE over 45 DTE; for directional we favor 45 over 90. Both align with the
    spec's bias toward the lower end of the window (more responsive Greeks, less capital tied up).
    """
    today = today or datetime.now(UTC).date()
    expiries = chain.expiries()
    for ex in expiries:
        dte = (ex - today).days
        if dte_min <= dte <= dte_max:
            return ex
    return None


def pick_strike_by_delta(
    quotes: Sequence[OptionQuote],
    *,
    right: OptionRight,
    delta_min: float,
    delta_max: float,
    spot: float,
    risk_free_rate: float,
    dividend_yield: float = 0.0,
    today: date | None = None,
) -> StrikePick | None:
    """Find the strike whose |delta| sits in [delta_min, delta_max] closest to the midpoint.

    Uses BS-derived delta from quote mid (since IV may not be supplied by broker).
    Skips contracts with no usable mid or where IV can't be solved.
    """
    today = today or datetime.now(UTC).date()
    candidates: list[StrikePick] = []
    target = (delta_min + delta_max) / 2.0
    for q in quotes:
        if q.contract.right is not right:
            continue
        if q.mid <= 0:
            continue
        T = year_fraction_to_expiry(today, q.contract.expiry)
        if T <= 0:
            continue
        sigma = q.iv
        if sigma is None or sigma <= 0:
            # Try to solve. If we can't, skip — happens for far-OTM low-bid contracts.
            from options_bot.data.greeks import implied_vol
            try:
                sigma = implied_vol(
                    market_price=q.mid, S=spot, K=q.contract.strike, T=T,
                    r=risk_free_rate, q=dividend_yield, is_call=(right is OptionRight.CALL),
                )
            except ValueError:
                continue
        greeks = bs_greeks(
            S=spot, K=q.contract.strike, T=T, r=risk_free_rate, q=dividend_yield,
            sigma=sigma, is_call=(right is OptionRight.CALL),
        )
        delta_abs = abs(greeks.delta)
        if delta_min <= delta_abs <= delta_max:
            candidates.append(StrikePick(quote=q, delta=greeks.delta, price=q.mid))
    if not candidates:
        return None
    # Pick the candidate whose |delta| is closest to the target.
    candidates.sort(key=lambda c: abs(abs(c.delta) - target))
    return candidates[0]


def pick_strike_at_offset(
    quotes: Sequence[OptionQuote],
    *,
    right: OptionRight,
    reference_strike: float,
    offset: float,
    expiry: date,
) -> OptionQuote | None:
    """Find the quote with strike == reference_strike + offset for the given right/expiry.

    Used for the long wings of an iron condor: once we've picked the short put at K,
    we want the long put at K - wing_width. Strikes are quantized by the listing so
    we accept the *closest* available strike within $0.50.
    """
    desired = reference_strike + offset
    candidates = [
        q for q in quotes
        if q.contract.right is right and q.contract.expiry == expiry
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda q: abs(q.contract.strike - desired))
    best = candidates[0]
    if abs(best.contract.strike - desired) > 0.5:
        return None
    return best


def liquidity_score(quote: OptionQuote) -> float:
    """0..1 score: rewards tight spreads and high OI. Used by conviction scoring."""
    if quote.mid <= 0:
        return 0.0
    spread_pct = quote.spread_pct_of_mid
    spread_component = max(0.0, 1.0 - (spread_pct / 0.10))  # spread >=10% of mid → 0
    oi_component = min(1.0, quote.open_interest / 2000.0)   # OI 2000+ saturates at 1.0
    return max(0.0, min(1.0, 0.6 * spread_component + 0.4 * oi_component))


def expected_move(spot: float, atm_iv: float, days_to_expiry: int) -> float:
    """1-sigma expected move over `days_to_expiry` days. Used to gauge whether short strikes
    sit outside the cone of expected price action."""
    if days_to_expiry <= 0 or atm_iv <= 0 or spot <= 0:
        return 0.0
    import math
    return spot * atm_iv * math.sqrt(days_to_expiry / 365.0)
