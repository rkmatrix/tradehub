"""Long straddle — buy ATM call + ATM put on the same expiry.

Used as a pre-earnings volatility play: thesis is that realized move on the event will
exceed the implied move priced into the straddle. We enter with earnings within
`earnings_within_days`, exit the morning after the announcement (IV crush is fastest
right then; holding longer just bleeds theta).

P&L:
- Cost (debit) = call_ask + put_ask (we pay both premiums)
- Max loss = debit (if underlying expires exactly at the strike — vanishingly rare)
- Max profit = unbounded; profitable if |move| > debit per share at expiry

Why it fits HIGH_IV_EVENT:
- Earnings vol pricing has known systematic biases; underlyings whose realized move
  consistently outpaces implied are targets (we proxy this via just-entering when
  earnings are imminent; refinement: only when implied move < trailing realized move).

Caveat (covered in the strategy_explainers doc): IV crush is real. If our move thesis
is wrong, both legs lose vega on the open after earnings even if the underlying moved
slightly — that's why the post-earnings exit is mandatory.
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
from options_bot.strategies.helpers import liquidity_score, select_expiry_in_dte_window


@dataclass(frozen=True, slots=True)
class LongStraddleParams:
    dte_min: int = 7
    dte_max: int = 21
    earnings_within_days: int = 7
    profit_take_multiple: float = 2.0
    stop_loss_pct: float = 0.50
    exit_morning_after_earnings: bool = True
    prior_win_rate: float = 0.45


class LongStraddleStrategy(Strategy):
    name = "long_straddle"

    def __init__(self, params: LongStraddleParams | None = None) -> None:
        self.params = params or LongStraddleParams()

    def scan(
        self,
        *,
        symbol: str,
        regime: RegimeSnapshot,
        chain: OptionChainSnapshot,
        risk_free_rate: float,
    ) -> StrategyProposal | None:
        if regime.regime is not Regime.HIGH_IV_EVENT:
            return None
        # Hard gate: we MUST have earnings within the window.
        if regime.days_to_earnings is None or regime.days_to_earnings > self.params.earnings_within_days:
            return None
        # Choose an expiry that contains the earnings event (typically the first weekly after).
        expiry = select_expiry_in_dte_window(chain, self.params.dte_min, self.params.dte_max)
        if expiry is None:
            return None
        today = datetime.now(UTC).date()
        dte = (expiry - today).days
        quotes = chain.by_expiry(expiry)
        spot = chain.spot
        # ATM = closest strike to spot. Find the ATM call and matching ATM put.
        atm_call = self._closest_atm(quotes, spot, OptionRight.CALL)
        atm_put = self._closest_atm(quotes, spot, OptionRight.PUT)
        if atm_call is None or atm_put is None:
            return None
        # Both legs must share a strike (true straddle, not strangle).
        if abs(atm_call.contract.strike - atm_put.contract.strike) > 0.01:
            # Pick whichever pair is closest to spot. We re-search for a common strike.
            common_strikes = {q.contract.strike for q in quotes if q.contract.right is OptionRight.CALL} & {
                q.contract.strike for q in quotes if q.contract.right is OptionRight.PUT
            }
            if not common_strikes:
                return None
            best_k = min(common_strikes, key=lambda k: abs(k - spot))
            atm_call = next((q for q in quotes if q.contract.right is OptionRight.CALL and q.contract.strike == best_k), None)
            atm_put = next((q for q in quotes if q.contract.right is OptionRight.PUT and q.contract.strike == best_k), None)
            if atm_call is None or atm_put is None:
                return None

        debit_per_share = atm_call.mid + atm_put.mid
        if debit_per_share <= 0:
            return None
        debit_per_spread = debit_per_share * 100.0
        max_loss_per_spread = debit_per_spread          # theoretical max — rarely realized
        # Practical max profit: cap at 5x debit for display. The actual upside is unbounded.
        max_profit_per_spread = 5.0 * debit_per_spread

        # Greeks: call + put (both long). Vega is large positive; theta large negative.
        net_delta = net_vega = net_theta = net_gamma = 0.0
        for q in (atm_call, atm_put):
            T = year_fraction_to_expiry(today, q.contract.expiry)
            sigma = q.iv
            if sigma is None or sigma <= 0:
                continue
            g = bs_greeks(S=spot, K=q.contract.strike, T=T, r=risk_free_rate, q=0.0,
                          sigma=sigma, is_call=(q.contract.right is OptionRight.CALL))
            net_delta += g.delta * 100.0
            net_vega += g.vega * 100.0
            net_theta += g.theta * 100.0
            net_gamma += g.gamma * 100.0

        # Conviction: high IV is necessary BUT we don't want IV to be at the 100th percentile
        # because crush risk is asymmetric. Sweet spot is IV-rank 70-90.
        iv_score = 1.0 if 70.0 <= regime.iv_rank <= 90.0 else max(0.0, 1.0 - abs(regime.iv_rank - 80.0) / 30.0)
        liq = (liquidity_score(atm_call) + liquidity_score(atm_put)) / 2.0
        # "Directional signal" doesn't apply; substitute earnings-proximity tightness.
        earn_tight = max(0.0, 1.0 - (regime.days_to_earnings or 0) / self.params.earnings_within_days)
        # Expected-move fit: implied move from straddle ÷ recent realized average. Higher is OK; we don't gate on this.
        em_fit = 0.5  # neutral; refine once we collect post-earnings realized stats
        conviction = 0.35 * iv_score + 0.25 * liq + 0.25 * earn_tight + 0.15 * em_fit

        legs = (
            OrderLeg(contract=atm_call.contract, side=OrderSide.BUY, ratio_qty=1),
            OrderLeg(contract=atm_put.contract, side=OrderSide.BUY, ratio_qty=1),
        )
        rationale = (
            f"{symbol}: IV Rank {regime.iv_rank:.0f} (high), earnings in "
            f"{regime.days_to_earnings} days → long straddle {dte} DTE at "
            f"${atm_call.contract.strike:.2f}, "
            f"debit ${debit_per_share:.2f} (= ${debit_per_spread:.0f}/spread). "
            f"Will exit at {int(self.params.profit_take_multiple*100)}% of cost, "
            f"{int(self.params.stop_loss_pct*100)}% loss, or morning after earnings."
        )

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
            leg_quotes=(atm_call, atm_put),
        )

    @staticmethod
    def _closest_atm(quotes: list[OptionQuote], spot: float, right: OptionRight) -> OptionQuote | None:
        candidates = [q for q in quotes if q.contract.right is right and q.mid > 0]
        if not candidates:
            return None
        candidates.sort(key=lambda q: abs(q.contract.strike - spot))
        return candidates[0]

    def manage(
        self,
        *,
        group: ManagedPositionGroup,
        current_quotes: Sequence[OptionQuote],
    ) -> ExitDecision | None:
        q_by_occ = {q.contract.occ_symbol: q for q in current_quotes}
        current_value_per_spread = 0.0
        any_missing = False
        for leg in group.legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                any_missing = True
                continue
            current_value_per_spread += q.mid * 100.0  # both legs long
        if any_missing:
            return None
        paid = group.max_loss_per_spread
        if current_value_per_spread >= self.params.profit_take_multiple * paid:
            return ExitDecision(close=True, reason=f"profit_take_{int(self.params.profit_take_multiple*100)}pct")
        if current_value_per_spread <= (1.0 - self.params.stop_loss_pct) * paid:
            return ExitDecision(close=True, reason=f"stop_loss_{int(self.params.stop_loss_pct*100)}pct")
        # Post-earnings exit: close the morning after earnings to avoid further IV crush.
        # Proxy: if days_open >= 2 we assume earnings has passed (entry window was ≤7 days pre-event).
        # A future refinement can pass the actual earnings date in via group metadata.
        if self.params.exit_morning_after_earnings and group.days_open >= 2:
            return ExitDecision(close=True, reason="post_earnings_exit")
        return None
