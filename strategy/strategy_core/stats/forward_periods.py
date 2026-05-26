"""Per-period forward-test summary stats.

Takes a stitched out-of-sample (OOS) equity curve from walk-forward and reports:
total return, CAGR, max drawdown, Sharpe, win-rate of positive months.

We compute stats for **trailing windows** measured from the END of the OOS curve:
"1y forward" = last 1 year of OOS, "2y forward" = last 2 years, etc.
"all" = the full OOS curve.

These are forward-tested results — the strategy did not see this data during
parameter selection.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ..risk.drawdown_governor import max_drawdown
from .sharpe import sharpe_ratio


@dataclass
class PerPeriodStats:
    period_label: str       # "1y", "2y", "3y", "all"
    period_years: float
    n_days: int
    start_date: str | None
    end_date: str | None
    total_return: float     # 0.14 = +14%
    cagr: float             # annualized
    max_drawdown: float     # -0.08 = -8% (negative)
    sharpe: float
    pct_positive_months: float  # 0.58 = 58% of months were positive
    final_equity: float
    initial_equity: float


def _slice_trailing(equity: pd.Series, years: float | None) -> pd.Series:
    if years is None or years <= 0:
        return equity
    if len(equity) == 0:
        return equity
    end = equity.index.max()
    start = end - pd.Timedelta(days=int(round(years * 365.25)))
    return equity.loc[equity.index >= start]


def _stats_for_window(eq: pd.Series, label: str, years_label: float) -> PerPeriodStats:
    if len(eq) < 2:
        return PerPeriodStats(
            period_label=label, period_years=years_label, n_days=int(len(eq)),
            start_date=None, end_date=None,
            total_return=0.0, cagr=0.0, max_drawdown=0.0, sharpe=0.0,
            pct_positive_months=0.0, final_equity=0.0, initial_equity=0.0,
        )
    initial = float(eq.iloc[0])
    final = float(eq.iloc[-1])
    total_ret = final / initial - 1.0
    years_actual = (eq.index[-1] - eq.index[0]).days / 365.25
    # Guard against complex CAGR when total_return ≤ -1 (full loss or worse)
    if years_actual > 0 and initial > 0 and (final / initial) > 0:
        cagr = float((final / initial) ** (1.0 / years_actual) - 1.0)
    else:
        cagr = -1.0  # represents a total or near-total loss
    rets = eq.pct_change().dropna()
    sr = sharpe_ratio(rets) if len(rets) >= 2 else 0.0
    mdd = max_drawdown(eq) if len(eq) >= 2 else 0.0
    # Monthly win rate
    monthly_ret = eq.resample("ME").last().pct_change().dropna()
    pct_pos = float((monthly_ret > 0).mean()) if len(monthly_ret) > 0 else 0.0
    return PerPeriodStats(
        period_label=label, period_years=years_label, n_days=int(len(eq)),
        start_date=str(eq.index[0].date()), end_date=str(eq.index[-1].date()),
        total_return=float(total_ret), cagr=float(cagr), max_drawdown=float(mdd),
        sharpe=float(sr), pct_positive_months=pct_pos,
        final_equity=final, initial_equity=initial,
    )


def compute_forward_period_stats(
    equity_curve: pd.Series,
    *,
    periods: tuple[tuple[str, float | None], ...] = (
        ("1y", 1.0),
        ("2y", 2.0),
        ("3y", 3.0),
        ("5y", 5.0),
        ("all", None),
    ),
) -> list[PerPeriodStats]:
    """Compute per-period stats for the given OOS equity curve.

    Returns a list of PerPeriodStats — periods longer than the curve's actual length
    are skipped (so on a 3-year curve, the "5y" entry is omitted).
    """
    if not isinstance(equity_curve.index, pd.DatetimeIndex):
        equity_curve = equity_curve.copy()
        equity_curve.index = pd.to_datetime(equity_curve.index)
    equity_curve = equity_curve.sort_index()
    if len(equity_curve) < 2:
        return []
    total_years = (equity_curve.index[-1] - equity_curve.index[0]).days / 365.25
    out: list[PerPeriodStats] = []
    for label, years in periods:
        if years is not None and years > total_years + 0.5:
            continue
        window = _slice_trailing(equity_curve, years)
        out.append(_stats_for_window(window, label, years if years is not None else total_years))
    return out


def serialize_period_stats(stats: list[PerPeriodStats]) -> list[dict]:
    return [asdict(s) for s in stats]


def deserialize_period_stats(data: list[dict]) -> list[PerPeriodStats]:
    return [PerPeriodStats(**d) for d in data]
