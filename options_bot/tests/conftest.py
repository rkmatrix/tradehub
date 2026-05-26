"""Shared test fixtures.

Build synthetic option chains so strategy tests don't need a live broker.
The synthetic chain uses BS pricing at a known IV — that gives us deterministic
deltas / mids so strike-selection logic can be asserted against expected outcomes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from options_bot.brokers.base import OptionChainSnapshot, OptionContract, OptionQuote, OptionRight
from options_bot.brokers.occ_symbol import encode_occ
from options_bot.data.greeks import bs_greeks


def make_synthetic_chain(
    underlying: str,
    spot: float,
    expiry: date,
    *,
    iv: float = 0.30,
    risk_free_rate: float = 0.045,
    strike_spacing: float = 5.0,
    strike_count_each_side: int = 14,
    ts: datetime | None = None,
    oi: int = 1000,
    volume: int = 500,
) -> OptionChainSnapshot:
    """Build a chain with strikes around spot, prices set to BS theoretical mid.

    All bid/ask are mid +/- 0.05 to satisfy liquidity gates by default; volume/OI are
    similarly generous. Tests that want to fail the liquidity gate override these.
    """
    ts = ts or datetime.now(UTC)
    today = ts.date()
    from options_bot.data.greeks import year_fraction_to_expiry
    T = year_fraction_to_expiry(today, expiry)
    quotes: list[OptionQuote] = []
    # Anchor strikes on round multiples of strike_spacing around spot
    base = round(spot / strike_spacing) * strike_spacing
    for i in range(-strike_count_each_side, strike_count_each_side + 1):
        K = base + i * strike_spacing
        if K <= 0:
            continue
        for right in (OptionRight.CALL, OptionRight.PUT):
            g = bs_greeks(S=spot, K=K, T=T, r=risk_free_rate, q=0.0, sigma=iv,
                          is_call=(right is OptionRight.CALL))
            mid = max(0.05, g.price)
            half_spread = max(0.02, mid * 0.01)  # 2% nominal spread → passes 5% gate
            occ = encode_occ(underlying, expiry, right, K)
            contract = OptionContract(occ_symbol=occ, underlying=underlying, expiry=expiry,
                                       strike=K, right=right)
            quotes.append(OptionQuote(
                contract=contract, bid=mid - half_spread, ask=mid + half_spread,
                last=mid, bid_size=10, ask_size=10, volume=volume, open_interest=oi,
                iv=iv, snapshot_ts=ts,
            ))
    return OptionChainSnapshot(underlying=underlying, snapshot_ts=ts, spot=spot, quotes=quotes)


@pytest.fixture
def synthetic_chain():
    return make_synthetic_chain(
        underlying="SPY",
        spot=500.0,
        expiry=(datetime.now(UTC) + timedelta(days=35)).date(),
    )


@pytest.fixture
def synthetic_chain_directional():
    return make_synthetic_chain(
        underlying="AAPL",
        spot=190.0,
        expiry=(datetime.now(UTC) + timedelta(days=60)).date(),
        iv=0.25,
    )


@pytest.fixture
def synthetic_chain_event():
    return make_synthetic_chain(
        underlying="NVDA",
        spot=120.0,
        expiry=(datetime.now(UTC) + timedelta(days=10)).date(),
        iv=0.60,  # high IV pre-earnings
        strike_spacing=2.5,
    )
