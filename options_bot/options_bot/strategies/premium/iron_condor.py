"""Iron condor — sells premium when IV is high and the underlying is range-bound.

Structure: short OTM put + long further-OTM put + short OTM call + long further-OTM call.
All four legs share an expiry; the puts and calls each form a credit vertical, and
together they're symmetric around the spot.

P&L profile:
- Max profit = net credit received. Achieved if underlying expires between the short strikes.
- Max loss = (wing width − credit). Achieved if underlying expires beyond either long strike.
- Two breakevens: short_put_strike − credit, short_call_strike + credit.

Why it fits HIGH_IV_RANGING: high IV inflates the credit; ranging tape gives the price
no reason to test the wings; theta decay is the engine of profitability.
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
from options_bot.regime.detector import Regime, RegimeSnapshot
from options_bot.strategies.base import (
    ExitDecision,
    ManagedPositionGroup,
    Strategy,
    StrategyProposal,
)
from options_bot.strategies.helpers import (
    expected_move,
    liquidity_score,
    pick_strike_at_offset,
    pick_strike_by_delta,
    select_expiry_in_dte_window,
)


@dataclass(frozen=True, slots=True)
class IronCondorParams:
    dte_min: int = 30
    dte_max: int = 45
    short_delta_min: float = 0.16
    short_delta_max: float = 0.30
    wing_width: float = 5.0
    profit_take_pct: float = 0.50          # close at 50% of credit
    stop_loss_multiple: float = 2.0        # close at 200% of credit lost
    time_stop_dte: int = 21
    prior_win_rate: float = 0.70


class IronCondorStrategy(Strategy):
    name = "iron_condor"

    def __init__(self, params: IronCondorParams | None = None) -> None:
        self.params = params or IronCondorParams()

    def scan(
        self,
        *,
        symbol: str,
        regime: RegimeSnapshot,
        chain: OptionChainSnapshot,
        risk_free_rate: float,
    ) -> StrategyProposal | None:
        # Regime gate: iron condor only in HIGH_IV_RANGING.
        if regime.regime is not Regime.HIGH_IV_RANGING:
            return None
        expiry = select_expiry_in_dte_window(chain, self.params.dte_min, self.params.dte_max)
        if expiry is None:
            return None
        today = datetime.now(UTC).date()
        dte = (expiry - today).days
        quotes = chain.by_expiry(expiry)
        spot = chain.spot

        # Pick short put and short call by delta. By convention short put has negative delta
        # (we want delta in [-0.30, -0.16]); the helper uses |delta|.
        short_put = pick_strike_by_delta(
            quotes, right=OptionRight.PUT,
            delta_min=self.params.short_delta_min, delta_max=self.params.short_delta_max,
            spot=spot, risk_free_rate=risk_free_rate, today=today,
        )
        short_call = pick_strike_by_delta(
            quotes, right=OptionRight.CALL,
            delta_min=self.params.short_delta_min, delta_max=self.params.short_delta_max,
            spot=spot, risk_free_rate=risk_free_rate, today=today,
        )
        if short_put is None or short_call is None:
            return None

        # Long wings at +/- wing_width from the shorts.
        long_put_q = pick_strike_at_offset(
            quotes, right=OptionRight.PUT,
            reference_strike=short_put.quote.contract.strike,
            offset=-self.params.wing_width,
            expiry=expiry,
        )
        long_call_q = pick_strike_at_offset(
            quotes, right=OptionRight.CALL,
            reference_strike=short_call.quote.contract.strike,
            offset=+self.params.wing_width,
            expiry=expiry,
        )
        if long_put_q is None or long_call_q is None:
            return None

        # Net credit per spread = (short_put.bid - long_put.ask) + (short_call.bid - long_call.ask).
        # We use mids for proposal pricing; the executor handles slippage by submitting a marketable
        # limit at the proposed limit. If fills are bad we cancel and re-evaluate next tick.
        sp_mid = short_put.quote.mid
        lp_mid = long_put_q.mid
        sc_mid = short_call.quote.mid
        lc_mid = long_call_q.mid
        credit_per_share = (sp_mid - lp_mid) + (sc_mid - lc_mid)
        if credit_per_share <= 0:
            # No edge — the math says we'd be paying to enter a credit spread. Skip.
            return None
        credit_per_spread = credit_per_share * 100.0
        max_loss_per_spread = (self.params.wing_width - credit_per_share) * 100.0
        if max_loss_per_spread <= 0:
            # Implies credit >= width, which is arbitrage-free impossible at fair value.
            # Treat as bad data.
            return None
        max_profit_per_spread = credit_per_spread

        # Net entry Greeks for the spread (sum across legs, sign per direction).
        legs_for_greeks = [
            (short_put.quote, -1),
            (long_put_q, +1),
            (short_call.quote, -1),
            (long_call_q, +1),
        ]
        net_delta = 0.0
        net_vega = 0.0
        net_theta = 0.0
        net_gamma = 0.0
        for q, sign in legs_for_greeks:
            T = year_fraction_to_expiry(today, q.contract.expiry)
            sigma = q.iv if q.iv and q.iv > 0 else None
            if sigma is None:
                # Use the short_put/short_call solved IV as a proxy; we already have valid Greeks for those.
                # Fall back: skip the Greeks contribution rather than guessing.
                continue
            g = bs_greeks(
                S=spot, K=q.contract.strike, T=T, r=risk_free_rate, q=0.0,
                sigma=sigma, is_call=(q.contract.right is OptionRight.CALL),
            )
            net_delta += sign * g.delta * 100.0  # dollar delta per contract
            net_vega += sign * g.vega * 100.0
            net_theta += sign * g.theta * 100.0
            net_gamma += sign * g.gamma * 100.0

        # Conviction scoring per spec: iv_rank_fit + liquidity + directional_signal + expected_move_fit
        # For an iron condor, directional_signal_strength is inversely correlated with regime ADX —
        # we want a NON-trending market, so low ADX scores higher.
        iv_rank_fit = max(0.0, min(1.0, (regime.iv_rank - 50.0) / 50.0))  # 0.0 at IV-rank 50, 1.0 at 100
        liq = (
            liquidity_score(short_put.quote)
            + liquidity_score(short_call.quote)
            + liquidity_score(long_put_q)
            + liquidity_score(long_call_q)
        ) / 4.0
        directional = max(0.0, min(1.0, 1.0 - (regime.adx / 50.0)))  # ADX 0 → 1.0, ADX 50 → 0
        # Expected move fit: shorts should sit OUTSIDE 1-sigma EM. The further, the safer.
        # We use the short put's IV as the ATM proxy here for simplicity.
        atm_iv_proxy = short_put.quote.iv or 0.3
        em = expected_move(spot, atm_iv_proxy, dte)
        if em <= 0:
            em_fit = 0.5
        else:
            put_distance = spot - short_put.quote.contract.strike
            call_distance = short_call.quote.contract.strike - spot
            nearest_distance = min(put_distance, call_distance)
            em_fit = max(0.0, min(1.0, nearest_distance / em))
        conviction = 0.35 * iv_rank_fit + 0.25 * liq + 0.25 * directional + 0.15 * em_fit

        legs = (
            OrderLeg(contract=short_put.quote.contract, side=OrderSide.SELL, ratio_qty=1),
            OrderLeg(contract=long_put_q.contract, side=OrderSide.BUY, ratio_qty=1),
            OrderLeg(contract=short_call.quote.contract, side=OrderSide.SELL, ratio_qty=1),
            OrderLeg(contract=long_call_q.contract, side=OrderSide.BUY, ratio_qty=1),
        )

        rationale = (
            f"{symbol}: IV Rank {regime.iv_rank:.0f} (high), ADX {regime.adx:.0f} (ranging) → "
            f"iron condor {dte} DTE, short strikes at "
            f"~{abs(short_put.delta):.2f} delta (${short_put.quote.contract.strike:.2f} put / "
            f"${short_call.quote.contract.strike:.2f} call), width ${self.params.wing_width:.0f}, "
            f"credit ${credit_per_share:.2f} (= ${credit_per_spread:.0f}/spread), "
            f"max loss ${max_loss_per_spread:.0f}, "
            f"breakevens ${short_put.quote.contract.strike - credit_per_share:.2f} / "
            f"${short_call.quote.contract.strike + credit_per_share:.2f}. "
            f"Will close at {int(self.params.profit_take_pct*100)}% profit (${credit_per_spread*self.params.profit_take_pct:.0f}) "
            f"or {int(self.params.stop_loss_multiple*100)}% loss "
            f"(${credit_per_spread*self.params.stop_loss_multiple:.0f}) or {self.params.time_stop_dte} DTE."
        )

        return StrategyProposal(
            strategy_name=self.name,
            symbol=symbol,
            legs=legs,
            net_credit_or_debit=credit_per_spread,
            max_loss_per_spread=max_loss_per_spread,
            max_profit_per_spread=max_profit_per_spread,
            entry_greeks={
                "delta": net_delta,
                "gamma": net_gamma,
                "vega": net_vega,
                "theta": net_theta,
            },
            conviction=conviction,
            rationale=rationale,
            leg_quotes=(short_put.quote, long_put_q, short_call.quote, long_call_q),
        )

    def manage(
        self,
        *,
        group: ManagedPositionGroup,
        current_quotes: Sequence[OptionQuote],
    ) -> ExitDecision | None:
        # Compute current cost-to-close per spread.
        # Net value to close = sum(long_legs_mid) - sum(short_legs_mid) [we pay this to exit].
        q_by_occ = {q.contract.occ_symbol: q for q in current_quotes}
        cost_to_close_per_spread = 0.0
        any_missing = False
        for leg in group.legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                any_missing = True
                continue
            sign = 1.0 if leg.qty > 0 else -1.0  # long leg costs to close => positive
            cost_to_close_per_spread += sign * q.mid * 100.0 * -1.0
            # Re-derive: closing a long position SELLS at mid (we receive mid).
            # Closing a short position BUYS at mid (we pay mid).
            # So cost_to_close = sum(short_legs_mid) - sum(long_legs_mid).
            # The math above flipped a sign; redo cleanly below.

        # Cleaner: recompute from scratch.
        cost_to_close_per_spread = 0.0
        for leg in group.legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                continue
            if leg.qty < 0:  # short leg: buying back costs us mid
                cost_to_close_per_spread += q.mid * 100.0
            else:            # long leg: selling returns us mid
                cost_to_close_per_spread -= q.mid * 100.0
        if any_missing:
            return None  # incomplete data this tick; wait

        # P&L per spread = credit_received - cost_to_close (positive = profit).
        credit_received = group.opened_credit_or_debit  # positive for a credit spread
        pnl_per_spread = credit_received - cost_to_close_per_spread

        # Profit take at 50% of credit.
        if pnl_per_spread >= self.params.profit_take_pct * credit_received:
            return ExitDecision(close=True, reason=f"profit_take_{int(self.params.profit_take_pct*100)}pct")

        # Stop loss at 200% of credit lost: loss = credit_received * stop_loss_multiple.
        if -pnl_per_spread >= self.params.stop_loss_multiple * credit_received:
            return ExitDecision(close=True, reason=f"stop_loss_{int(self.params.stop_loss_multiple*100)}pct")

        # Time stop. Days to expiry of the (single) expiry shared by all legs.
        first_leg = group.legs[0]
        today = datetime.now(UTC).date()
        dte = (first_leg.contract.expiry - today).days
        if dte <= self.params.time_stop_dte:
            return ExitDecision(close=True, reason=f"time_stop_{self.params.time_stop_dte}dte")

        return None
