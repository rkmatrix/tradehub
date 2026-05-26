"""IV Rank / IV Percentile with realized-vol bootstrap.

IV Rank = (current_iv - 52w_min) / (52w_max - 52w_min). Tells you where current
implied vol sits in its own 1-year range. 78 means "near the high; options are
expensive relative to typical for this name".

Cold-start problem: we don't have 252 days of IV history for a name we just started
tracking. Per the design decision, we use realized-vol *percentile* as a stand-in
until iv_history has accumulated >= iv_rank_min_days_before_using_iv days for the
symbol. RV-rank and IV-rank diverge — especially around earnings — but on average
they correlate strongly enough to keep the regime detector functional during cold
start. The user's strategy explainers doc covers this trade-off.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from options_bot.persistence.db import connect


@dataclass(frozen=True, slots=True)
class IVRankResult:
    rank: float                # 0..100
    source: str                # "iv_history" | "rv_proxy" | "insufficient_data"
    days_used: int


def record_iv_observation(
    db_path: str,
    symbol: str,
    observation_date: date,
    atm_iv_30d: float,
    realized_vol_20d: float | None = None,
) -> None:
    """Persist today's ATM 30-day IV and realized vol for the symbol."""
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO iv_history (symbol, date, atm_iv_30d, realized_vol_20d)
            VALUES (?, ?, ?, ?)
            """,
            (symbol, observation_date.isoformat(), atm_iv_30d, realized_vol_20d),
        )


def compute_iv_rank(
    db_path: str,
    symbol: str,
    current_iv: float,
    *,
    lookback_days: int = 252,
    min_days_for_iv_rank: int = 60,
) -> IVRankResult:
    """Return IV Rank 0..100 from history, or RV percentile if too little IV history."""
    with connect(db_path) as conn:
        # Pull all IV observations within lookback window.
        rows = conn.execute(
            """
            SELECT atm_iv_30d, realized_vol_20d FROM iv_history
            WHERE symbol = ?
              AND date >= date('now', ?)
            ORDER BY date DESC
            """,
            (symbol, f"-{lookback_days} days"),
        ).fetchall()

    ivs = np.array([r["atm_iv_30d"] for r in rows if r["atm_iv_30d"] is not None], dtype=float)
    rvs = np.array([r["realized_vol_20d"] for r in rows if r["realized_vol_20d"] is not None], dtype=float)

    if len(ivs) >= min_days_for_iv_rank:
        iv_min = float(np.min(ivs))
        iv_max = float(np.max(ivs))
        if iv_max - iv_min < 1e-9:
            return IVRankResult(rank=50.0, source="iv_history", days_used=len(ivs))
        rank = 100.0 * (current_iv - iv_min) / (iv_max - iv_min)
        return IVRankResult(rank=max(0.0, min(100.0, rank)), source="iv_history", days_used=len(ivs))

    # Bootstrap: use the percentile of *today's* RV vs historical RV. The caller
    # passed current_iv, but for the proxy we need a current RV. We approximate
    # by using the most recent RV row as the "current" RV — it's what's freshest
    # in the cache. If no RV is present at all, return insufficient_data and let
    # the detector fall back to a neutral regime label.
    if len(rvs) < 20:
        return IVRankResult(rank=50.0, source="insufficient_data", days_used=len(rvs))
    current_rv = float(rvs[0])  # rows are DESC; first row is most recent
    pct = float((rvs < current_rv).mean() * 100.0)
    return IVRankResult(rank=pct, source="rv_proxy", days_used=len(rvs))
