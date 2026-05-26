"""Debit vertical spread — directional with defined risk.

Bull call spread (UP trend): long ATM call (delta ~0.40-0.50) + short further-OTM call.
Bear put spread (DOWN trend): long ATM put (|delta| ~0.40-0.50) + short further-OTM put.

P&L:
- Cost (debit) = long_ask - short_bid (we pay this)
- Max loss = debit (lose the full premium if underlying doesn't move our way)
- Max profit = width - debit (cap; the short cap limits upside in exchange for lower cost)

Why it fits LOW_IV_TRENDING:
- Low IV means options are cheap, so we pay less premium for the directional bet
- Trending tape gives the trade a reason to move our way
- Defined risk: even if we're wrong, the loss is bounded
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from options_bot.brokers.base import (
    OptionChainSnapshot,
    OptionQuote,
    OptionRight,
    OrderLeg,
    OrderSide,
)
from options_bot.data.greeks import bs_greeks, year_fraction_to_expiry
from options_bot.regime.detector import Regime, RegimeSnapshot, TrendDirection
from options_bot.strategies.base import (
    ExitDecision,
    ManagedPositionGroup,
    Strategy,
    StrategyProposal,
)
from options_bot.strategies.helpers import (
    liquidity_score,
    pick_strike_at_offset,
    pick_strike_by_delta,
    select_expiry_in_dte_window,
)


@dataclass(frozen=True, slots=True)
class DebitVerticalParams:
    dte_min: int = 45
    dte_max: int = 90
    long_delta_min: float = 0.40
    long_delta_max: float = 0.50
    width: float = 5.0
    profit_take_multiple: float = 2.0     # close at 2x cost (100% gain)
    stop_loss_pct: float = 0.50           # close at 50% loss
    time_stop_dte: int = 21
    prior_win_rate: float = 0.50


class DebitVerticalStrategy(Strategy):
    name = "debit_vertical"

    def __init__(self, params: DebitVerticalParams | None = None) -> None:
        self.params = params or DebitVerticalParams()

    def scan(
        self,
        *,
        symbol: str,
        regime: RegimeSnapshot,
        chain: OptionChainSnapshot,
        risk_free_rate: float,
    ) -> StrategyProposal | None:
        if regime.regime is not Regime.LOW_IV_TRENDING:
            return None
        if regime.trend_direction is TrendDirection.FLAT:
            return None
        is_bullish = regime.trend_direction is TrendDirection.UP
        right = OptionRight.CALL if is_bullish else OptionRight.PUT
        # For bull call spread, long is below short (sell higher strike).
        # For bear put spread, long is above short (sell lower strike).
        wing_offset = +self.params.width if is_bullish else -self.params.width

        expiry = select_expiry_in_dte_window(chain, self.params.dte_min, self.params.dte_max)
        if expiry is None:
            return None
        today = datetime.now(UTC).date()
        dte = (expiry - today).days
        quotes = chain.by_expiry(expiry)
        spot = chain.spot

        long_pick = pick_strike_by_delta(
            quotes, right=right,
            delta_min=self.params.long_delta_min, delta_max=self.params.long_delta_max,
            spot=spot, risk_free_rate=risk_free_rate, today=today,
        )
        if long_pick is None:
            return None
        short_quote = pick_strike_at_offset(
            quotes, right=right,
            reference_strike=long_pick.quote.contract.strike,
            offset=wing_offset,
            expiry=expiry,
        )
        if short_quote is None:
            return None

        debit_per_share = long_pick.quote.mid - short_quote.mid
        if debit_per_share <= 0:
            # Inverted pricing — likely stale quotes or strike pick error; skip.
            return None
        debit_per_spread = debit_per_share * 100.0
        max_loss_per_spread = debit_per_spread
        max_profit_per_spread = (self.params.width - debit_per_share) * 100.0
        if max_profit_per_spread <= 0:
            return None

        # Greeks: long - short.
        legs_for_greeks = [(long_pick.quote, +1), (short_quote, -1)]
        net_delta = net_vega = net_theta = net_gamma = 0.0
        for q, sign in legs_for_greeks:
            T = year_fraction_to_expiry(today, q.contract.expiry)
            sigma = q.iv
            if sigma is None or sigma <= 0:
                continue
            g = bs_greeks(S=spot, K=q.contract.strike, T=T, r=risk_free_rate, q=0.0,
                          sigma=sigma, is_call=(right is OptionRight.CALL))
            net_delta += sign * g.delta * 100.0
            net_vega += sign * g.vega * 100.0
            net_theta += sign * g.theta * 100.0
            net_gamma += sign * g.gamma * 100.0

        # Conviction: IV-rank fit (we want LOW iv → score high when iv_rank low),
        # liquidity, directional signal strength (ADX-derived), expected_move_fit
        iv_rank_fit = max(0.0, min(1.0, (50.0 - regime.iv_rank) / 50.0))  # 1.0 at IV-rank 0, 0 at 50
        liq = (liquidity_score(long_pick.quote) + liquidity_score(short_quote)) / 2.0
        directional = max(0.0, min(1.0, (regime.adx - 25.0) / 25.0))  # ADX 25 → 0, ADX 50 → 1
        # Expected_move_fit: long strike is close to spot (high delta means close to ATM);
        # we *want* the move to traverse to the short strike. Higher EM relative to width = better fit.
        atm_iv = long_pick.quote.iv or 0.3
        from options_bot.strategies.helpers import expected_move
        em = expected_move(spot, atm_iv, dte)
        em_fit = max(0.0, min(1.0, em / self.params.width)) if self.params.width > 0 else 0.0
        conviction = 0.35 * iv_rank_fit + 0.25 * liq + 0.25 * directional + 0.15 * em_fit

        legs = (
            OrderLeg(contract=long_pick.quote.contract, side=OrderSide.BUY, ratio_qty=1),
            OrderLeg(contract=short_quote.contract, side=OrderSide.SELL, ratio_qty=1),
        )

        direction_word = "bull call" if is_bullish else "bear put"
        rationale = (
            f"{symbol}: IV Rank {regime.iv_rank:.0f} (low), ADX {regime.adx:.0f} "
            f"({regime.trend_direction.value}-trending) → "
            f"{direction_word} debit spread {dte} DTE, "
            f"long ${long_pick.quote.contract.strike:.2f} @ ~{abs(long_pick.delta):.2f} delta, "
            f"short ${short_quote.contract.strike:.2f}, width ${self.params.width:.0f}, "
            f"debit ${debit_per_share:.2f} (= ${debit_per_spread:.0f}/spread), "
            f"max loss ${max_loss_per_spread:.0f}, max profit ${max_profit_per_spread:.0f}. "
            f"Will close at ${debit_per_share * self.params.profit_take_multiple:.2f} "
            f"({int(self.params.profit_take_multiple*100)}% of cost) "
            f"or {int(self.params.stop_loss_pct*100)}% loss "
            f"(${debit_per_share * (1 - self.params.stop_loss_pct):.2f}) "
            f"or {self.params.time_stop_dte} DTE."
        )

        # Debit is negative-credit in our sign convention (we PAY to enter).
        return StrategyProposal(
            strategy_name=self.name,
            symbol=symbol,
            legs=legs,
            net_credit_or_debit=-debit_per_spread,
            max_loss_per_spread=max_loss_per_spread,
            max_profit_per_spread=max_profit_per_spread,
            entry_greeks={"delta": net_delta, "gamma": net_gamma, "vega": net_vega, "theta": net_theta},
            conviction=conviction,
            rationale=rationale,
            leg_quotes=(long_pick.quote, short_quote),
        )

    def manage(
        self,
        *,
        group: ManagedPositionGroup,
        current_quotes: Sequence[OptionQuote],
    ) -> ExitDecision | None:
        q_by_occ = {q.contract.occ_symbol: q for q in current_quotes}
        # Current value to close = long_mid - short_mid (per spread, dollars).
        current_value_per_spread = 0.0
        any_missing = False
        for leg in group.legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                any_missing = True
                continue
            sign = 1.0 if leg.qty > 0 else -1.0
            current_value_per_spread += sign * q.mid * 100.0
        if any_missing:
            return None
        # Debit paid = abs(opened_credit_or_debit); we stored debit as positive max_loss.
        paid_per_spread = group.max_loss_per_spread
        # Profit take: current value >= profit_take_multiple * paid.
        if current_value_per_spread >= self.params.profit_take_multiple * paid_per_spread:
            return ExitDecision(close=True, reason=f"profit_take_{int(self.params.profit_take_multiple*100)}pct")
        # Stop loss: current value <= (1 - stop_loss_pct) * paid.
        if current_value_per_spread <= (1.0 - self.params.stop_loss_pct) * paid_per_spread:
            return ExitDecision(close=True, reason=f"stop_loss_{int(self.params.stop_loss_pct*100)}pct")
        # Time stop.
        today = datetime.now(UTC).date()
        dte = (group.legs[0].contract.expiry - today).days
        if dte <= self.params.time_stop_dte:
            return ExitDecision(close=True, reason=f"time_stop_{self.params.time_stop_dte}dte")
        return None
