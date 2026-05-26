"""Portfolio-level risk: Greek limits and circuit breakers.

Greek caps protect against subtle ways a portfolio of individually-OK trades can become
collectively wrong:
- Net delta too large: a market move blows you up despite each trade being "defined risk"
- Net vega: a vol shock disproportionately hits you
- Net theta: ideally positive for premium-sellers; large negative theta means you're
  paying decay every day

Circuit breakers protect against the *behavior* of the system: if today is going badly,
stop opening new trades; if this week is going badly, stop everything until I look.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class CircuitState(str, Enum):
    OK = "ok"
    HALT_NEW_ENTRIES = "halt_new_entries"   # daily breaker — keep managing existing positions
    HALT_ALL = "halt_all"                   # weekly breaker — also stop management; manual reset required


@dataclass(frozen=True, slots=True)
class PortfolioGreeks:
    """Per-share/per-vol-point/per-day units. Multiply by contract count for dollar effect."""
    net_delta: float       # shares-equivalent (1 unit = $1 underlying move = $1 portfolio change)
    net_gamma: float
    net_vega: float        # per 1 vol point ($)
    net_theta: float       # per day ($)


@dataclass(frozen=True, slots=True)
class PortfolioLimits:
    delta_per_spy_share: float          # net |delta| <= this * (equity / spy_price)
    vega_per_vol_point_pct: float       # |vega| <= this * equity
    theta_daily_warning_pct: float      # if theta < this * equity (negative), warn


@dataclass(frozen=True, slots=True)
class GreekBreachReport:
    delta_ok: bool
    vega_ok: bool
    theta_warn: bool
    messages: tuple[str, ...]


def check_portfolio_greeks(
    greeks: PortfolioGreeks,
    equity: float,
    spy_price: float,
    limits: PortfolioLimits,
) -> GreekBreachReport:
    """Evaluate portfolio Greeks against limits. Returns booleans + human-readable messages.

    The engine treats `delta_ok=False` or `vega_ok=False` as a block on new entries
    that would *worsen* the breach. `theta_warn` is just a warning (logged + notified).
    """
    messages: list[str] = []
    if spy_price <= 0 or equity <= 0:
        return GreekBreachReport(False, False, False, ("invalid equity or SPY price",))

    delta_cap = limits.delta_per_spy_share * (equity / spy_price)
    delta_ok = abs(greeks.net_delta) <= delta_cap
    if not delta_ok:
        messages.append(
            f"net delta {greeks.net_delta:+.2f} exceeds cap {delta_cap:+.2f} "
            f"({limits.delta_per_spy_share} * equity/SPY)"
        )

    vega_cap = limits.vega_per_vol_point_pct * equity
    vega_ok = abs(greeks.net_vega) <= vega_cap
    if not vega_ok:
        messages.append(
            f"net vega {greeks.net_vega:+.0f} exceeds cap {vega_cap:+.0f} "
            f"(1-vol move > {limits.vega_per_vol_point_pct:.1%} of equity)"
        )

    theta_threshold = limits.theta_daily_warning_pct * equity  # negative
    theta_warn = greeks.net_theta < theta_threshold
    if theta_warn:
        messages.append(
            f"daily theta {greeks.net_theta:+.0f} is below warning threshold {theta_threshold:+.0f}"
        )

    return GreekBreachReport(delta_ok, vega_ok, theta_warn, tuple(messages))


def evaluate_circuit_breakers(
    *,
    intraday_pnl_pct: float,          # signed; -0.04 = -4% on the day
    weekly_drawdown_pct: float,       # nonneg; peak-to-trough in last 7 days
    daily_loss_limit_pct: float,      # e.g. 0.03
    weekly_drawdown_limit_pct: float, # e.g. 0.08
) -> tuple[CircuitState, str]:
    if weekly_drawdown_pct >= weekly_drawdown_limit_pct:
        return CircuitState.HALT_ALL, (
            f"weekly drawdown {weekly_drawdown_pct:.2%} >= {weekly_drawdown_limit_pct:.2%}; "
            f"halting all activity until manual reset"
        )
    if intraday_pnl_pct <= -abs(daily_loss_limit_pct):
        return CircuitState.HALT_NEW_ENTRIES, (
            f"intraday P&L {intraday_pnl_pct:.2%} hit daily loss limit "
            f"-{daily_loss_limit_pct:.2%}; halting new entries (management continues)"
        )
    return CircuitState.OK, "ok"
