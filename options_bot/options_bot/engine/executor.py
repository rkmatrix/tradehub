"""Order lifecycle.

Steps for entering a trade:
1. Receive StrategyProposal from a strategy's scan().
2. Quote-refresh the proposal's legs (the quotes used to *build* the proposal may already
   be stale by the time we get here).
3. Run pre-trade gates: liquidity (per leg), per-trade max loss, concentration.
4. Run sizing (Kelly-capped fixed fractional).
5. Run portfolio Greek check — if it would put us in breach, refuse.
6. Build and submit OrderRequest.
7. On fill, record the trade row.

Every decision (whether to enter, why we skipped) is logged to `decisions`.

Steps for managing:
- For each open trade row, group legs into ManagedPositionGroup, fetch fresh quotes,
  call strategy.manage(), and on ExitDecision route a closing combo order.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from options_bot.brokers.base import (
    BrokerAdapter,
    OptionQuote,
    OrderLeg,
    OrderRequest,
    OrderSide,
    Position,
    TimeInForce,
)
from options_bot.observability.logger import get_logger
from options_bot.persistence.db import (
    connect,
    log_decision,
    record_trade_close,
    record_trade_open,
)
from options_bot.risk.portfolio import (
    PortfolioGreeks,
    PortfolioLimits,
    check_portfolio_greeks,
)
from options_bot.risk.pre_trade import (
    LiquidityLimits,
    check_combo_liquidity,
    check_concentration,
    check_per_trade_max_loss,
)
from options_bot.risk.sizing import SizingInputs, size_position
from options_bot.strategies.base import (
    ExitDecision,
    ManagedPositionGroup,
    Strategy,
    StrategyProposal,
)

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    db_path: str
    liquidity_limits: LiquidityLimits
    portfolio_limits: PortfolioLimits
    per_trade_max_loss_pct: float
    per_strategy_concentration_pct: float
    per_symbol_concentration_pct: float
    kelly_fraction_cap: float
    min_conviction: float
    prior_win_rates: dict[str, float]


class Executor:
    def __init__(self, broker: BrokerAdapter, config: ExecutorConfig) -> None:
        self._broker = broker
        self._config = config

    async def consider_entry(
        self,
        proposal: StrategyProposal,
        *,
        regime_label: str,
        equity: float,
        spy_price: float,
        portfolio_greeks: PortfolioGreeks,
        existing_strategy_exposure: float,
        existing_symbol_exposure: float,
    ) -> None:
        """Run the full gating pipeline on a proposal. Logs every outcome."""
        ctx: dict[str, Any] = {
            "proposal_credit_or_debit": proposal.net_credit_or_debit,
            "proposal_max_loss": proposal.max_loss_per_spread,
            "proposal_max_profit": proposal.max_profit_per_spread,
            "entry_greeks_per_spread": proposal.entry_greeks,
            "conviction": proposal.conviction,
        }

        if proposal.conviction < self._config.min_conviction:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=f"conviction {proposal.conviction:.2f} < {self._config.min_conviction:.2f}",
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Liquidity gate — uses the quotes the proposal was built with.
        liq_quotes = {q.contract.occ_symbol: q for q in proposal.leg_quotes}
        liq_result = check_combo_liquidity(proposal.legs, liq_quotes, self._config.liquidity_limits)
        if not liq_result.passed:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason="liquidity: " + "; ".join(liq_result.failed_reasons),
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Per-trade max loss gate.
        max_loss_gate = check_per_trade_max_loss(
            proposal.max_loss_per_spread, equity, self._config.per_trade_max_loss_pct,
        )
        if not max_loss_gate.passed:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=max_loss_gate.failed_reasons[0],
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Sizing (Kelly-capped).
        # Payoff ratio for credit strategies: credit / (max_loss). For debit: max_profit/cost.
        if proposal.net_credit_or_debit > 0:
            # credit strategy: avg_win=credit, avg_loss=max_loss (we use full max loss as the loss leg)
            payoff = proposal.net_credit_or_debit / proposal.max_loss_per_spread if proposal.max_loss_per_spread > 0 else 0.0
        else:
            payoff = proposal.max_profit_per_spread / abs(proposal.net_credit_or_debit) if proposal.net_credit_or_debit else 0.0

        prior_p = self._config.prior_win_rates.get(proposal.strategy_name, 0.5)
        sized = size_position(
            SizingInputs(
                equity=equity,
                max_loss_per_spread=proposal.max_loss_per_spread,
                per_trade_max_loss_pct=self._config.per_trade_max_loss_pct,
                prior_win_rate=prior_p,
                payoff_ratio=payoff,
                kelly_fraction_cap=self._config.kelly_fraction_cap,
            )
        )
        ctx["sizing"] = {
            "spread_qty": sized.spread_qty,
            "capital_at_risk": sized.capital_at_risk,
            "raw_kelly": sized.raw_kelly,
            "kelly_used": sized.kelly_fraction_used,
            "notes": sized.notes,
        }
        if sized.spread_qty <= 0:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=f"sizing returned 0 spreads ({sized.notes})",
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Concentration gates.
        new_capital_at_risk = sized.capital_at_risk
        strat_gate = check_concentration(
            bucket_name=f"strategy[{proposal.strategy_name}]",
            new_capital_at_risk=new_capital_at_risk,
            existing_bucket_exposure=existing_strategy_exposure,
            equity=equity,
            max_pct=self._config.per_strategy_concentration_pct,
        )
        if not strat_gate.passed:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=strat_gate.failed_reasons[0],
                conviction=proposal.conviction, context=ctx,
            )
            return
        sym_gate = check_concentration(
            bucket_name=f"symbol[{proposal.symbol}]",
            new_capital_at_risk=new_capital_at_risk,
            existing_bucket_exposure=existing_symbol_exposure,
            equity=equity,
            max_pct=self._config.per_symbol_concentration_pct,
        )
        if not sym_gate.passed:
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=sym_gate.failed_reasons[0],
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Portfolio Greeks: simulate the *post-entry* portfolio and refuse if breaching.
        post_delta = portfolio_greeks.net_delta + proposal.entry_greeks.get("delta", 0.0) * sized.spread_qty
        post_vega = portfolio_greeks.net_vega + proposal.entry_greeks.get("vega", 0.0) * sized.spread_qty
        post_theta = portfolio_greeks.net_theta + proposal.entry_greeks.get("theta", 0.0) * sized.spread_qty
        post_gamma = portfolio_greeks.net_gamma + proposal.entry_greeks.get("gamma", 0.0) * sized.spread_qty
        post = PortfolioGreeks(net_delta=post_delta, net_gamma=post_gamma, net_vega=post_vega, net_theta=post_theta)
        breach = check_portfolio_greeks(post, equity, spy_price, self._config.portfolio_limits)
        if not (breach.delta_ok and breach.vega_ok):
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason="portfolio_greek_breach: " + "; ".join(breach.messages),
                conviction=proposal.conviction, context=ctx,
            )
            return

        # All gates passed — place the order.
        client_oid = f"opt-{proposal.strategy_name}-{uuid.uuid4().hex[:10]}"
        # Limit price: for combo orders, sign convention varies by broker. We send the
        # absolute net credit/debit and rely on the side composition of the legs.
        limit_price = abs(proposal.net_credit_or_debit) / 100.0   # convert per-spread $ back to per-share
        request = OrderRequest(
            legs=proposal.legs,
            spread_qty=sized.spread_qty,
            limit_price=-limit_price if proposal.net_credit_or_debit > 0 else limit_price,
            time_in_force=TimeInForce.DAY,
            client_order_id=client_oid,
        )

        try:
            result = await self._broker.place_order(request)
        except Exception as e:
            log.exception("order_submission_failed", error=str(e))
            log_decision(
                self._config.db_path,
                symbol=proposal.symbol, regime=regime_label,
                strategy_considered=proposal.strategy_name,
                action="skip", reason=f"order_submission_failed: {e}",
                conviction=proposal.conviction, context=ctx,
            )
            return

        # Persist trade row even if it's only accepted/pending — fills are reconciled later.
        legs_payload = [
            {
                "occ": leg.contract.occ_symbol,
                "underlying": leg.contract.underlying,
                "expiry": leg.contract.expiry.isoformat(),
                "strike": leg.contract.strike,
                "right": leg.contract.right.value,
                "side": leg.side.value,
                "ratio_qty": leg.ratio_qty,
                "spread_qty": sized.spread_qty,
            }
            for leg in proposal.legs
        ]
        trade_id = record_trade_open(
            self._config.db_path,
            symbol=proposal.symbol,
            strategy=proposal.strategy_name,
            regime_at_entry=regime_label,
            legs=legs_payload,
            credit_or_debit=proposal.net_credit_or_debit * sized.spread_qty,
            max_loss=proposal.max_loss_per_spread * sized.spread_qty,
            max_profit=proposal.max_profit_per_spread * sized.spread_qty,
            entry_greeks={k: v * sized.spread_qty for k, v in proposal.entry_greeks.items()},
            broker_order_id=result.broker_order_id,
            rationale=proposal.rationale,
        )
        ctx["order"] = {"broker_order_id": result.broker_order_id, "status": result.status.value}
        log_decision(
            self._config.db_path,
            symbol=proposal.symbol, regime=regime_label,
            strategy_considered=proposal.strategy_name,
            action="enter", reason=proposal.rationale,
            conviction=proposal.conviction, context=ctx,
        )
        log.info(
            "trade_opened",
            trade_id=trade_id,
            symbol=proposal.symbol,
            strategy=proposal.strategy_name,
            spread_qty=sized.spread_qty,
            broker_order_id=result.broker_order_id,
        )

    async def consider_exit(
        self,
        *,
        strategy: Strategy,
        group: ManagedPositionGroup,
        current_quotes: list[OptionQuote],
    ) -> ExitDecision | None:
        decision = strategy.manage(group=group, current_quotes=current_quotes)
        if decision is None or not decision.close:
            return decision
        # Build a closing combo order: every leg's side flips relative to entry.
        closing_legs = tuple(
            OrderLeg(
                contract=leg.contract,
                side=OrderSide.BUY if leg.qty < 0 else OrderSide.SELL,
                ratio_qty=abs(leg.qty) // _spread_qty_from_group(group),
            )
            for leg in group.legs
        )
        # Use NBBO mid for the closing limit; if it doesn't fill we'll re-evaluate next tick.
        q_by_occ = {q.contract.occ_symbol: q for q in current_quotes}
        net_close_price = 0.0
        for leg in closing_legs:
            q = q_by_occ.get(leg.contract.occ_symbol)
            if q is None:
                continue
            sign = 1.0 if leg.side is OrderSide.BUY else -1.0
            net_close_price += sign * q.mid
        request = OrderRequest(
            legs=closing_legs,
            spread_qty=_spread_qty_from_group(group),
            limit_price=net_close_price,
            time_in_force=TimeInForce.DAY,
            client_order_id=f"close-{group.trade_id}-{uuid.uuid4().hex[:6]}",
        )
        try:
            result = await self._broker.place_order(request)
        except Exception as e:
            log.exception("close_submission_failed", trade_id=group.trade_id, error=str(e))
            return decision
        # Compute approximate realized P&L from current quotes (broker reconciles actual).
        opened = group.opened_credit_or_debit
        cost_to_close = sum(
            (q_by_occ[leg.contract.occ_symbol].mid * 100.0) * (1.0 if leg.qty < 0 else -1.0)
            for leg in group.legs
            if leg.contract.occ_symbol in q_by_occ
        )
        realized_pnl = opened - cost_to_close
        record_trade_close(
            self._config.db_path,
            group.trade_id,
            exit_reason=decision.reason,
            realized_pnl=realized_pnl,
        )
        log_decision(
            self._config.db_path,
            symbol=group.symbol, regime="(exit)", strategy_considered=group.strategy_name,
            action="exit", reason=decision.reason,
            conviction=None,
            context={"trade_id": group.trade_id, "realized_pnl_estimate": realized_pnl,
                     "broker_close_order_id": result.broker_order_id},
        )
        log.info("trade_closed", trade_id=group.trade_id, reason=decision.reason, realized_pnl=realized_pnl)
        return decision


def _spread_qty_from_group(group: ManagedPositionGroup) -> int:
    # All legs of an iron condor / vertical share the same |qty| = spread_qty * leg_ratio.
    # For symmetric strategies leg_ratio==1, so |qty| == spread_qty.
    if not group.legs:
        return 0
    return abs(group.legs[0].qty)


def group_open_positions(
    positions: Iterable[Position],
    db_path: str,
) -> list[ManagedPositionGroup]:
    """Reconstruct ManagedPositionGroup objects by joining live broker positions against
    open `trades` rows from the DB. We match by OCC symbol membership."""
    # Pull all open trades.
    open_trades: list[dict[str, Any]] = []
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, opened_utc, symbol, strategy, regime_at_entry, legs_json, "
            "credit_or_debit, max_loss, max_profit FROM trades WHERE closed_utc IS NULL"
        ).fetchall()
        for r in rows:
            open_trades.append(dict(r))
    by_occ: dict[str, Position] = {p.contract.occ_symbol: p for p in positions}
    today = datetime.now(UTC).date()
    groups: list[ManagedPositionGroup] = []
    for trade in open_trades:
        legs_meta = json.loads(trade["legs_json"])
        leg_positions: list[Position] = []
        for leg_meta in legs_meta:
            pos = by_occ.get(leg_meta["occ"])
            if pos is not None:
                leg_positions.append(pos)
        if not leg_positions:
            # Could be: trade pending fill, or already closed but broker hasn't synced.
            continue
        opened_date = datetime.fromisoformat(trade["opened_utc"]).date()
        # Per-spread max loss/profit — divide by spread_qty if known. We don't store
        # spread_qty explicitly; reconstruct from leg meta.
        spread_qty = int(legs_meta[0].get("spread_qty", 1)) if legs_meta else 1
        groups.append(
            ManagedPositionGroup(
                strategy_name=trade["strategy"],
                symbol=trade["symbol"],
                trade_id=int(trade["id"]),
                legs=tuple(leg_positions),
                opened_credit_or_debit=float(trade["credit_or_debit"]) / max(spread_qty, 1),
                max_loss_per_spread=float(trade["max_loss"]) / max(spread_qty, 1),
                max_profit_per_spread=float(trade["max_profit"]) / max(spread_qty, 1),
                days_open=(today - opened_date).days,
            )
        )
    return groups
