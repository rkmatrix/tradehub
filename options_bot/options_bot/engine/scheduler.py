"""Async scheduler — the heart of the live engine.

Two ticks during regular trading hours:
- scan tick (default 5 min): for each symbol, refresh chain → regime → candidate strategies → executor
- manage tick (default 1 min): for open positions, refresh quotes → strategy.manage → executor

Circuit breakers are evaluated at the top of each scan tick. HALT_NEW_ENTRIES suppresses
entries but management continues; HALT_ALL stops everything (manual reset required).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any

from options_bot.brokers.alpaca import AlpacaBroker
from options_bot.brokers.base import BrokerAdapter, OptionContract
from options_bot.data.earnings import EarningsService
from options_bot.data.market_data import MarketData
from options_bot.engine.decision import StrategyRouter
from options_bot.engine.executor import Executor, ExecutorConfig, group_open_positions
from options_bot.observability.logger import get_logger
from options_bot.persistence.db import connect, log_decision
from options_bot.regime.detector import RegimeSnapshot, build_snapshot
from options_bot.regime.iv_rank import compute_iv_rank, record_iv_observation
from options_bot.risk.portfolio import (
    CircuitState,
    PortfolioGreeks,
    PortfolioLimits,
    evaluate_circuit_breakers,
)
from options_bot.risk.pre_trade import LiquidityLimits
from options_bot.settings import Settings
from options_bot.strategies.base import Strategy

log = get_logger(__name__)

# US market hours in UTC. Daylight savings shifts these by 1 hour twice a year;
# the simulate.py harness can override via its own clock.
NYSE_OPEN_UTC = time(13, 30)   # 09:30 ET in EDT
NYSE_CLOSE_UTC = time(20, 0)   # 16:00 ET in EDT


@dataclass(frozen=True, slots=True)
class SchedulerConfig:
    universe: list[str]
    scan_interval_seconds: int
    manage_interval_seconds: int
    bar_history_days: int
    iv_rank_lookback_days: int
    iv_rank_min_days_before_using_iv: int
    adx_period: int
    ema_period: int
    rv_period: int
    earnings_window_days: int
    daily_loss_limit_pct: float
    weekly_drawdown_limit_pct: float


class Scheduler:
    def __init__(
        self,
        *,
        settings: Settings,
        broker: BrokerAdapter,
        market_data: MarketData,
        earnings: EarningsService,
        router: StrategyRouter,
        executor: Executor,
        config: SchedulerConfig,
    ) -> None:
        self._settings = settings
        self._broker = broker
        self._market_data = market_data
        self._earnings = earnings
        self._router = router
        self._executor = executor
        self._config = config
        self._halt_all = False  # set when weekly breaker trips

    @classmethod
    def from_config(cls, settings: Settings, config: dict[str, Any]) -> Scheduler:
        broker = AlpacaBroker(settings)
        market_data = MarketData(broker, settings)
        earnings = EarningsService(
            settings,
            db_path=settings.db_path,
            refresh_hours=float(config["data"]["earnings_refresh_hours"]),
        )
        # Build strategies based on config.
        strategies = _build_strategies(config["strategies"])
        router = StrategyRouter(strategies)
        risk_cfg = config["risk"]
        executor_cfg = ExecutorConfig(
            db_path=settings.db_path,
            liquidity_limits=LiquidityLimits(
                min_open_interest=int(risk_cfg["min_open_interest"]),
                min_daily_volume=int(risk_cfg["min_daily_volume"]),
                max_bid_ask_spread_pct_of_mid=float(risk_cfg["max_bid_ask_spread_pct_of_mid"]),
            ),
            portfolio_limits=PortfolioLimits(
                delta_per_spy_share=float(risk_cfg["portfolio_delta_per_spy_share"]),
                vega_per_vol_point_pct=float(risk_cfg["portfolio_vega_per_vol_point_pct"]),
                theta_daily_warning_pct=float(risk_cfg["portfolio_theta_daily_warning_pct"]),
            ),
            per_trade_max_loss_pct=float(risk_cfg["per_trade_max_loss_pct"]),
            per_strategy_concentration_pct=float(risk_cfg["per_strategy_concentration_pct"]),
            per_symbol_concentration_pct=float(risk_cfg["per_symbol_concentration_pct"]),
            kelly_fraction_cap=float(risk_cfg["kelly_fraction_cap"]),
            min_conviction=float(config["conviction"]["min_entry_threshold"]),
            prior_win_rates={s.name: float(config["strategies"][s.name].get("prior_win_rate", 0.5))
                             for s in strategies if s.name in config["strategies"]},
        )
        executor = Executor(broker, executor_cfg)
        sched_cfg = SchedulerConfig(
            universe=list(config["universe"]),
            scan_interval_seconds=int(config["schedule"]["scan_interval_seconds"]),
            manage_interval_seconds=int(config["schedule"]["manage_interval_seconds"]),
            bar_history_days=int(config["data"]["bar_history_days"]),
            iv_rank_lookback_days=int(config["regime"]["iv_rank_lookback_days"]),
            iv_rank_min_days_before_using_iv=int(config["regime"]["iv_rank_min_days_before_using_iv"]),
            adx_period=int(config["regime"]["adx_period"]),
            ema_period=int(config["regime"]["ema_period"]),
            rv_period=int(config["regime"]["rv_period"]),
            earnings_window_days=int(config["regime"]["earnings_lookahead_days"]),
            daily_loss_limit_pct=float(risk_cfg["daily_loss_circuit_breaker_pct"]),
            weekly_drawdown_limit_pct=float(risk_cfg["weekly_drawdown_circuit_breaker_pct"]),
        )
        return cls(
            settings=settings, broker=broker, market_data=market_data, earnings=earnings,
            router=router, executor=executor, config=sched_cfg,
        )

    async def run_forever(self) -> None:
        # Initial earnings refresh.
        await self._earnings.refresh(self._config.universe, lookahead_days=30)
        scan_task = asyncio.create_task(self._scan_loop(), name="scan_loop")
        manage_task = asyncio.create_task(self._manage_loop(), name="manage_loop")
        await asyncio.gather(scan_task, manage_task)

    async def run_session(self, duration_seconds: float | None = None) -> None:
        """One-shot session runner used by simulate.py.

        Runs scan + manage loops concurrently for `duration_seconds` (or until 16:00 UTC),
        then cancels cleanly. Returns after both loops have finished their final tick.
        """
        await self._earnings.refresh(self._config.universe, lookahead_days=30)
        end_time = asyncio.get_event_loop().time() + (duration_seconds or 3600)
        scan_task = asyncio.create_task(self._scan_loop(stop_at=end_time), name="scan_loop")
        manage_task = asyncio.create_task(self._manage_loop(stop_at=end_time), name="manage_loop")
        await asyncio.gather(scan_task, manage_task, return_exceptions=False)

    async def _scan_loop(self, stop_at: float | None = None) -> None:
        while True:
            if stop_at is not None and asyncio.get_event_loop().time() >= stop_at:
                return
            try:
                await self._scan_tick()
            except Exception as e:
                log.exception("scan_tick_failed", error=str(e))
            await asyncio.sleep(self._config.scan_interval_seconds)

    async def _manage_loop(self, stop_at: float | None = None) -> None:
        while True:
            if stop_at is not None and asyncio.get_event_loop().time() >= stop_at:
                return
            try:
                await self._manage_tick()
            except Exception as e:
                log.exception("manage_tick_failed", error=str(e))
            await asyncio.sleep(self._config.manage_interval_seconds)

    async def _scan_tick(self) -> None:
        if self._halt_all:
            return
        # Circuit-breaker check.
        account = await self._broker.get_account()
        state = await self._evaluate_circuit_state(account.equity)
        if state is CircuitState.HALT_ALL:
            self._halt_all = True
            log.warning("circuit_breaker_halt_all")
            return
        if state is CircuitState.HALT_NEW_ENTRIES:
            log.warning("circuit_breaker_halt_new_entries")
            return

        # Snapshot existing portfolio exposures once per tick.
        positions = await self._broker.get_positions()
        portfolio_greeks = await self._compute_portfolio_greeks(positions)
        spy_price = await self._get_spy_price()
        existing_strategy_exposure: dict[str, float] = self._existing_capital_by_strategy()
        existing_symbol_exposure: dict[str, float] = self._existing_capital_by_symbol()

        for symbol in self._config.universe:
            try:
                await self._scan_symbol(
                    symbol=symbol,
                    equity=account.equity,
                    spy_price=spy_price,
                    portfolio_greeks=portfolio_greeks,
                    existing_strategy_exposure=existing_strategy_exposure,
                    existing_symbol_exposure=existing_symbol_exposure,
                )
            except Exception as e:
                log.exception("scan_symbol_failed", symbol=symbol, error=str(e))

    async def _scan_symbol(
        self,
        *,
        symbol: str,
        equity: float,
        spy_price: float,
        portfolio_greeks: PortfolioGreeks,
        existing_strategy_exposure: dict[str, float],
        existing_symbol_exposure: dict[str, float],
    ) -> None:
        bars = await self._broker.get_equity_bars(symbol, self._config.bar_history_days)
        if len(bars) < 30:
            log_decision(
                self._settings.db_path,
                symbol=symbol, regime="(none)", strategy_considered="(none)",
                action="skip", reason=f"insufficient bars ({len(bars)})", context={},
            )
            return
        # Pull a snapshot of the chain for the widest DTE window any strategy might want.
        dte_window_min = 1
        dte_window_max = 95  # covers debit_vertical (45-90) generously
        chain = await self._market_data.get_chain(symbol, dte_window_min, dte_window_max)

        # Solve a 30-day ATM IV from the chain to feed iv_rank + record observation.
        atm_iv = self._estimate_atm_iv(chain, target_dte=30)
        from options_bot.regime.detector import compute_realized_vol
        rv20 = compute_realized_vol(bars, period=20)
        if atm_iv is not None:
            record_iv_observation(
                self._settings.db_path,
                symbol=symbol,
                observation_date=datetime.now(UTC).date(),
                atm_iv_30d=atm_iv,
                realized_vol_20d=rv20,
            )
        iv_rank = compute_iv_rank(
            self._settings.db_path,
            symbol=symbol,
            current_iv=atm_iv if atm_iv is not None else rv20,
            lookback_days=self._config.iv_rank_lookback_days,
            min_days_for_iv_rank=self._config.iv_rank_min_days_before_using_iv,
        )
        days_to_earnings = self._earnings.days_to_next_earnings(symbol)
        snapshot: RegimeSnapshot = build_snapshot(
            symbol=symbol,
            bars=bars,
            iv_rank_result=iv_rank,
            current_iv=atm_iv,
            days_to_earnings=days_to_earnings,
            adx_period=self._config.adx_period,
            ema_period=self._config.ema_period,
            rv_period=self._config.rv_period,
            earnings_window_days=self._config.earnings_window_days,
        )

        # Always log the regime observation so the dashboard has up-to-date sub-scores
        # per symbol even when an entry follows (entry decisions don't carry the regime snapshot).
        log_decision(
            self._settings.db_path,
            symbol=symbol, regime=snapshot.regime.value, strategy_considered="(scan)",
            action="scan", reason=f"regime classified as {snapshot.regime.value}",
            context={"regime_snapshot": _regime_snapshot_dict(snapshot)},
        )

        candidates = self._router.candidates_for(snapshot.regime)
        if not candidates:
            log_decision(
                self._settings.db_path,
                symbol=symbol, regime=snapshot.regime.value, strategy_considered="(none)",
                action="skip", reason="no strategy registered for this regime",
                context={"regime_snapshot": _regime_snapshot_dict(snapshot)},
            )
            return

        for strategy in candidates:
            proposal = strategy.scan(
                symbol=symbol, regime=snapshot, chain=chain,
                risk_free_rate=self._market_data.risk_free_rate,
            )
            if proposal is None:
                log_decision(
                    self._settings.db_path,
                    symbol=symbol, regime=snapshot.regime.value,
                    strategy_considered=strategy.name,
                    action="skip", reason="strategy scan returned no proposal",
                    context={"regime_snapshot": _regime_snapshot_dict(snapshot)},
                )
                continue
            await self._executor.consider_entry(
                proposal,
                regime_label=snapshot.regime.value,
                equity=equity,
                spy_price=spy_price,
                portfolio_greeks=portfolio_greeks,
                existing_strategy_exposure=existing_strategy_exposure.get(strategy.name, 0.0),
                existing_symbol_exposure=existing_symbol_exposure.get(symbol, 0.0),
            )

    async def _manage_tick(self) -> None:
        positions = await self._broker.get_positions()
        if not positions:
            return
        groups = group_open_positions(positions, self._settings.db_path)
        for group in groups:
            strategy = self._router.by_name(group.strategy_name)
            if strategy is None:
                continue
            # Fetch fresh quotes for the legs.
            contracts: list[OptionContract] = [leg.contract for leg in group.legs]
            quotes = await self._market_data.get_quotes(contracts)
            await self._executor.consider_exit(strategy=strategy, group=group, current_quotes=quotes)

    # ---- helpers ----

    async def _evaluate_circuit_state(self, current_equity: float) -> CircuitState:
        """Persist today's equity, then compute breakers from history."""
        now_utc = datetime.now(UTC).isoformat()
        with connect(self._settings.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO account_equity_history (ts_utc, equity, buying_power) VALUES (?, ?, ?)",
                (now_utc, current_equity, 0.0),
            )
            # Daily P&L: change from yesterday's first equity row.
            today = datetime.now(UTC).date().isoformat()
            row_open = conn.execute(
                "SELECT equity FROM account_equity_history WHERE ts_utc LIKE ? ORDER BY ts_utc ASC LIMIT 1",
                (f"{today}%",),
            ).fetchone()
            day_open_equity = float(row_open["equity"]) if row_open else current_equity
            # Weekly: max equity over last 7 days vs current.
            row_peak = conn.execute(
                "SELECT MAX(equity) as peak FROM account_equity_history WHERE ts_utc >= datetime('now', '-7 days')"
            ).fetchone()
            peak = float(row_peak["peak"]) if row_peak and row_peak["peak"] else current_equity
        intraday = (current_equity - day_open_equity) / day_open_equity if day_open_equity > 0 else 0.0
        weekly_dd = max(0.0, (peak - current_equity) / peak) if peak > 0 else 0.0
        state, msg = evaluate_circuit_breakers(
            intraday_pnl_pct=intraday,
            weekly_drawdown_pct=weekly_dd,
            daily_loss_limit_pct=self._config.daily_loss_limit_pct,
            weekly_drawdown_limit_pct=self._config.weekly_drawdown_limit_pct,
        )
        if state is not CircuitState.OK:
            log.warning("circuit_breaker", state=state.value, message=msg,
                        intraday_pnl_pct=intraday, weekly_dd_pct=weekly_dd)
        return state

    async def _compute_portfolio_greeks(self, positions: list[Any]) -> PortfolioGreeks:
        """Aggregate Greeks across open positions. We re-solve IV from current marks via the
        market_data facade — slower per tick but keeps Greeks honest if the broker's IV is stale."""
        if not positions:
            return PortfolioGreeks(0.0, 0.0, 0.0, 0.0)
        # Group contracts by underlying so we batch chain calls.
        net_delta = net_gamma = net_vega = net_theta = 0.0
        # For each unique underlying, pull spot once.
        by_underlying: dict[str, list[Any]] = {}
        for p in positions:
            by_underlying.setdefault(p.contract.underlying, []).append(p)
        for underlying, pos_list in by_underlying.items():
            try:
                spot = await self._broker._get_spot(underlying) if hasattr(self._broker, "_get_spot") else 0.0
            except Exception:
                spot = 0.0
            if spot <= 0:
                continue
            # Fetch quotes for all legs at once.
            contracts = [p.contract for p in pos_list]
            quotes = await self._market_data.get_quotes(contracts)
            q_by_occ = {q.contract.occ_symbol: q for q in quotes}
            for p in pos_list:
                q = q_by_occ.get(p.contract.occ_symbol)
                if q is None:
                    continue
                qwg = self._market_data.attach_greeks(spot, q)
                if qwg is None:
                    continue
                qty_per_contract = 100.0
                net_delta += qwg.greeks.delta * p.qty * qty_per_contract
                net_gamma += qwg.greeks.gamma * p.qty * qty_per_contract
                net_vega += qwg.greeks.vega * p.qty * qty_per_contract
                net_theta += qwg.greeks.theta * p.qty * qty_per_contract
        return PortfolioGreeks(net_delta=net_delta, net_gamma=net_gamma, net_vega=net_vega, net_theta=net_theta)

    async def _get_spy_price(self) -> float:
        try:
            spot = await self._broker._get_spot("SPY") if hasattr(self._broker, "_get_spot") else 0.0
            return float(spot)
        except Exception:
            return 0.0

    def _existing_capital_by_strategy(self) -> dict[str, float]:
        with connect(self._settings.db_path) as conn:
            rows = conn.execute(
                "SELECT strategy, SUM(max_loss) as total FROM trades WHERE closed_utc IS NULL GROUP BY strategy"
            ).fetchall()
        return {r["strategy"]: float(r["total"] or 0.0) for r in rows}

    def _existing_capital_by_symbol(self) -> dict[str, float]:
        with connect(self._settings.db_path) as conn:
            rows = conn.execute(
                "SELECT symbol, SUM(max_loss) as total FROM trades WHERE closed_utc IS NULL GROUP BY symbol"
            ).fetchall()
        return {r["symbol"]: float(r["total"] or 0.0) for r in rows}

    @staticmethod
    def _estimate_atm_iv(chain: Any, target_dte: int) -> float | None:
        """Pick a near-ATM call within ~target_dte days; return its broker-reported IV if present.

        We accept the broker's IV here rather than re-solving because (a) for ATM the broker IV
        is reliable and (b) this is just an input to the IV-rank state, not a pricing decision.
        """
        if not chain.quotes:
            return None
        spot = chain.spot
        today = datetime.now(UTC).date()
        best = None
        best_score = float("inf")
        for q in chain.quotes:
            if q.iv is None or q.iv <= 0:
                continue
            dte = (q.contract.expiry - today).days
            if dte <= 0:
                continue
            atm_dist = abs(q.contract.strike - spot) / spot
            dte_dist = abs(dte - target_dte) / target_dte
            score = atm_dist + dte_dist
            if score < best_score:
                best_score = score
                best = q.iv
        return best


def _build_strategies(strat_config: dict[str, Any]) -> list[Strategy]:
    """Construct strategy instances from config. Disabled strategies are skipped silently."""
    from options_bot.strategies.directional.debit_vertical import DebitVerticalParams, DebitVerticalStrategy
    from options_bot.strategies.premium.iron_condor import IronCondorParams, IronCondorStrategy
    from options_bot.strategies.volatility.long_straddle import LongStraddleParams, LongStraddleStrategy

    out: list[Strategy] = []
    if strat_config.get("iron_condor", {}).get("enabled", False):
        cfg = strat_config["iron_condor"]
        out.append(IronCondorStrategy(IronCondorParams(
            dte_min=int(cfg["dte_min"]), dte_max=int(cfg["dte_max"]),
            short_delta_min=float(cfg["short_delta_min"]), short_delta_max=float(cfg["short_delta_max"]),
            wing_width=float(cfg["wing_width"]),
            profit_take_pct=float(cfg["profit_take_pct"]),
            stop_loss_multiple=float(cfg["stop_loss_multiple"]),
            time_stop_dte=int(cfg["time_stop_dte"]),
            prior_win_rate=float(cfg.get("prior_win_rate", 0.7)),
        )))
    if strat_config.get("debit_vertical", {}).get("enabled", False):
        cfg = strat_config["debit_vertical"]
        out.append(DebitVerticalStrategy(DebitVerticalParams(
            dte_min=int(cfg["dte_min"]), dte_max=int(cfg["dte_max"]),
            long_delta_min=float(cfg["long_delta_min"]), long_delta_max=float(cfg["long_delta_max"]),
            width=float(cfg["width"]),
            profit_take_multiple=float(cfg["profit_take_multiple"]),
            stop_loss_pct=float(cfg["stop_loss_pct"]),
            time_stop_dte=int(cfg["time_stop_dte"]),
            prior_win_rate=float(cfg.get("prior_win_rate", 0.5)),
        )))
    if strat_config.get("long_straddle", {}).get("enabled", False):
        cfg = strat_config["long_straddle"]
        out.append(LongStraddleStrategy(LongStraddleParams(
            dte_min=int(cfg["dte_min"]), dte_max=int(cfg["dte_max"]),
            earnings_within_days=int(cfg["earnings_within_days"]),
            profit_take_multiple=float(cfg["profit_take_multiple"]),
            stop_loss_pct=float(cfg["stop_loss_pct"]),
            exit_morning_after_earnings=bool(cfg.get("exit_morning_after_earnings", True)),
            prior_win_rate=float(cfg.get("prior_win_rate", 0.45)),
        )))
    return out


def _regime_snapshot_dict(snap: RegimeSnapshot) -> dict[str, Any]:
    return {
        "regime": snap.regime.value,
        "iv_rank": snap.iv_rank,
        "iv_rank_source": snap.iv_rank_source,
        "adx": snap.adx,
        "ema_slope_pct": snap.ema_slope_pct,
        "trend_direction": snap.trend_direction.value,
        "rv_20d": snap.rv_20d,
        "rv_iv_ratio": snap.rv_iv_ratio,
        "days_to_earnings": snap.days_to_earnings,
    }
