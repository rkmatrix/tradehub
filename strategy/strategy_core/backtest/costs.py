"""Cost model: spread + commission + slippage + hard ADV capacity cap.

Slippage model (square-root of participation, market-impact textbook form):
    slippage_bps = k * sqrt(trade_notional / ADV_notional)
We charge slippage on the *signed* trade direction, but the absolute cost is always
positive (a 100bps slippage means you bought 100bps higher or sold 100bps lower than
the reference price).

ADV cap: trades requesting more than `adv_participation_cap * trailing_adv` are
**refused** (capped at the cap). This prevents the backtest from quietly assuming
infinite liquidity.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CostModel:
    spread_bps: float = 2.0  # round-trip half-spread cost (one-way)
    commission_per_share: float = 0.0  # Alpaca commission-free; modeled for IBKR etc.
    commission_min_per_trade: float = 0.0
    slippage_k_bps: float = 10.0  # market-impact coefficient for sqrt model
    adv_participation_cap: float = 0.05  # max fraction of trailing 20-day ADV per trade

    def slippage_bps(self, trade_notional: float, adv_notional: float) -> float:
        """Estimated slippage in basis points for a single trade."""
        if adv_notional <= 0:
            return 0.0
        participation = trade_notional / adv_notional
        return float(self.slippage_k_bps * np.sqrt(participation))

    def trade_cost(
        self,
        *,
        signed_shares: float,
        price: float,
        adv_notional: float,
    ) -> tuple[float, float]:
        """Compute (capped_signed_shares, total_cost_in_dollars) for a trade.

        Returns:
          (capped_shares, cost_dollars). `capped_shares` may be smaller in magnitude
          than `signed_shares` if the trade exceeds the ADV cap. `cost_dollars` is
          positive and includes spread, commission, and slippage on `capped_shares`.
        """
        if signed_shares == 0 or price <= 0:
            return signed_shares, 0.0
        cap_notional = self.adv_participation_cap * adv_notional if adv_notional > 0 else float("inf")
        cap_shares_abs = cap_notional / price if cap_notional != float("inf") else float("inf")
        sign = np.sign(signed_shares)
        capped_abs = min(abs(signed_shares), cap_shares_abs)
        capped = float(sign * capped_abs)

        notional = abs(capped) * price
        spread_cost = notional * (self.spread_bps / 10_000.0)
        slip_cost = notional * (self.slippage_bps(notional, adv_notional) / 10_000.0)
        commission = max(abs(capped) * self.commission_per_share, self.commission_min_per_trade if capped != 0 else 0.0)
        return capped, float(spread_cost + slip_cost + commission)
