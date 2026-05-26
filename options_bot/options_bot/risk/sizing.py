"""Position sizing.

Two layers:
1. Fixed-fractional cap: never risk more than per_trade_max_loss_pct on a single trade.
2. Kelly-fraction cap: at most 0.5x Kelly, where Kelly = p - (1-p)/b
   p = win rate prior (config-supplied; refined from realized stats once >= 30 closed trades)
   b = payoff ratio = expected_win / expected_loss

For options strategies, "1 unit of risk" is `max_loss_per_spread` (already known from
the spread's strike/width math). So spread_count = floor(allowed_risk / max_loss_per_spread).
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SizingInputs:
    equity: float
    max_loss_per_spread: float       # dollar max loss per single spread
    per_trade_max_loss_pct: float    # e.g. 0.02 = 2% of equity per trade
    prior_win_rate: float            # 0..1
    payoff_ratio: float              # avg_win / avg_loss; for defined-risk: credit/(width-credit)
    kelly_fraction_cap: float = 0.5  # never go above 0.5x Kelly


@dataclass(frozen=True, slots=True)
class SizingResult:
    spread_qty: int
    capital_at_risk: float
    kelly_fraction_used: float
    raw_kelly: float
    notes: str


def kelly(p: float, b: float) -> float:
    """Kelly fraction: f* = p - (1-p)/b. Returns 0 (no bet) if b<=0 or p<=0."""
    if b <= 0 or p <= 0:
        return 0.0
    return p - (1.0 - p) / b


def size_position(inputs: SizingInputs) -> SizingResult:
    """Return spread_qty for a defined-risk options spread under both caps.

    Why both caps:
    - Per-trade cap is a hard floor: no matter what Kelly says, never lose >2% on one trade.
    - Half-Kelly cap is a guard against over-aggressive sizing when priors look favorable
      but variance is high; full Kelly is theoretically optimal for log-wealth growth but
      has a brutal drawdown profile in practice. Half-Kelly is the industry compromise.
    """
    if inputs.max_loss_per_spread <= 0:
        return SizingResult(
            spread_qty=0,
            capital_at_risk=0.0,
            kelly_fraction_used=0.0,
            raw_kelly=0.0,
            notes="max_loss_per_spread is non-positive; refusing to size",
        )
    if inputs.equity <= 0:
        return SizingResult(0, 0.0, 0.0, 0.0, "equity is non-positive")

    fixed_frac_capital = inputs.equity * inputs.per_trade_max_loss_pct
    raw_kelly = kelly(inputs.prior_win_rate, inputs.payoff_ratio)
    capped_kelly = max(0.0, min(raw_kelly, raw_kelly * inputs.kelly_fraction_cap))
    # capped_kelly applies *over total bankroll*; allowed_risk is the smaller of:
    # - fixed_frac cap
    # - capped_kelly * equity
    kelly_capital = max(0.0, capped_kelly * inputs.equity)
    allowed_capital = min(fixed_frac_capital, kelly_capital) if kelly_capital > 0 else fixed_frac_capital

    qty = math.floor(allowed_capital / inputs.max_loss_per_spread)
    qty = max(0, qty)
    return SizingResult(
        spread_qty=qty,
        capital_at_risk=qty * inputs.max_loss_per_spread,
        kelly_fraction_used=capped_kelly,
        raw_kelly=raw_kelly,
        notes=(
            f"fixed_frac=${fixed_frac_capital:,.0f}, kelly_capital=${kelly_capital:,.0f}, "
            f"allowed=${allowed_capital:,.0f}, per_spread_risk=${inputs.max_loss_per_spread:,.2f}"
        ),
    )
