"""
Layer 5: Opening Range Strategy -- Master Orchestrator
State machine per symbol that wires all 7 intelligence layers together.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import numpy as np

from ai.agents.base_agent import AgentContext
from ai.agents.votes import FusedDecision

from .or_intelligence.range_engine import RangeEngine, OpeningRange
from .or_intelligence.breakout_detector import BreakoutDetector, BreakoutSignal
from .or_intelligence.premarket_analyzer import PreMarketAnalyzer, PreMarketContext
from .or_intelligence.or_agents import create_or_agent_brain

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")

STATES = (
    "PRE_MARKET",
    "WAITING_FOR_OPEN",
    "COLLECTING_RANGE",
    "RANGE_ESTABLISHED",
    "BREAKOUT_DETECTED",
    "WAITING_FOR_RETEST",
    "READY_TO_ENTER",
    "IN_TRADE",
    "SESSION_DONE",
)


@dataclass
class ORTradeSignal:
    """Complete trade signal produced by the strategy."""
    symbol: str
    direction: str         # "LONG" or "SHORT"
    entry_price: float
    stop_loss: float
    take_profit_t1: float  # 1.0R
    take_profit_t2: float  # 1.5R
    take_profit_t3: float  # 2.0R
    risk_amount: float
    position_size: float
    confidence: float
    setup_grade: str       # "A", "B", "C"
    reasons: List[str] = field(default_factory=list)
    agent_decision: Optional[FusedDecision] = None
    premarket_ctx: Optional[PreMarketContext] = None
    breakout_signal: Optional[BreakoutSignal] = None
    opening_range: Optional[OpeningRange] = None
    timestamp: datetime = field(default_factory=datetime.utcnow)

    @property
    def risk_reward_ratio(self) -> float:
        if self.risk_amount <= 0:
            return 0.0
        return abs(self.take_profit_t2 - self.entry_price) / self.risk_amount


@dataclass
class _SymbolState:
    """Tracks state machine state for a single symbol."""
    state: str = "PRE_MARKET"
    breakout: Optional[BreakoutSignal] = None
    retest_bar_count: int = 0
    entry_attempts: int = 0
    trades_today: int = 0
    daily_pnl: float = 0.0
    in_position: bool = False


class OpeningRangeStrategy:
    """
    Master orchestrator for the 7-layer Opening Range Scalping system.
    Processes 1-minute bars through a per-symbol state machine.
    """

    def __init__(self, config: dict, data_provider=None):
        self.config = config
        self.symbols: List[str] = config.get("symbols", [])

        self.min_conviction: float = config.get("min_conviction", 0.45)
        self.max_fake_prob: float = config.get("max_fake_prob", 0.60)
        self.min_confidence: float = config.get("min_confidence", 0.55)
        self.risk_reward_ratio: float = config.get("risk_reward_ratio", 2.0)
        self.stop_buffer_pct: float = config.get("stop_buffer_pct", 0.0015)
        self.max_risk_per_trade_pct: float = config.get("max_risk_per_trade_pct", 0.01)
        self.max_positions: int = config.get("max_positions", 2)
        self.max_daily_trades: int = config.get("max_daily_trades", 6)
        self.max_daily_loss_pct: float = config.get("max_daily_loss_pct", 0.03)
        self.max_retest_candles: int = config.get("max_retest_candles", 10)
        self.retest_proximity_pct: float = config.get("retest_proximity_pct", 0.002)
        self.session_cutoff: dtime = dtime(11, 0)
        cutoff_min = config.get("no_entry_after_minutes", 90)
        h, m = divmod(cutoff_min, 60)
        self.session_cutoff = dtime(9 + h, 30 + m) if (30 + m) < 60 else dtime(10 + h, (30 + m) - 60)

        self.range_engine = RangeEngine(config)
        self.breakout_detector = BreakoutDetector(config)
        self.premarket_analyzer = PreMarketAnalyzer(config, data_provider)
        self.agent_brain = create_or_agent_brain(config)

        self._states: Dict[str, _SymbolState] = {}
        self._premarket: Dict[str, PreMarketContext] = {}
        self._open_positions: int = 0
        self._account_equity: float = 0.0
        self._total_daily_pnl: float = 0.0

        self._adaptive_params: Dict[str, Any] = {}

        logger.info(
            "OpeningRangeStrategy initialized: %d symbols, conviction>=%.2f, fake<=%.2f, conf>=%.2f",
            len(self.symbols), self.min_conviction, self.max_fake_prob, self.min_confidence,
        )

    def set_adaptive_params(self, params: Dict[str, Any]) -> None:
        self._adaptive_params = params
        if "min_conviction" in params:
            self.min_conviction = params["min_conviction"]
        if "max_fake_prob" in params:
            self.max_fake_prob = params["max_fake_prob"]
        if "retest_proximity_pct" in params:
            self.retest_proximity_pct = params["retest_proximity_pct"]
        if "agent_weights" in params:
            self.agent_brain.set_agent_weights(params["agent_weights"])

    def set_account_equity(self, equity: float) -> None:
        self._account_equity = equity

    def set_open_positions(self, count: int) -> None:
        self._open_positions = count

    def run_premarket(self) -> Dict[str, PreMarketContext]:
        self._premarket = self.premarket_analyzer.analyze_all()

        for sym, ctx in self._premarket.items():
            if ctx.daily_atr > 0:
                self.range_engine.set_reference_data(
                    sym,
                    daily_atr=ctx.daily_atr,
                    avg_volume=ctx.avg_volume_1m,
                    overnight_range={
                        "high": ctx.overnight_range_high,
                        "low": ctx.overnight_range_low,
                    } if ctx.overnight_range_high > 0 else None,
                )
                self.breakout_detector.set_avg_volume(sym, ctx.avg_volume_1m)

        return self._premarket

    def reset_daily(self) -> None:
        self._states = {sym: _SymbolState() for sym in self.symbols}
        self._open_positions = 0
        self._total_daily_pnl = 0.0
        self.range_engine.reset_daily(self.symbols)
        self.breakout_detector.reset_daily(self.symbols)

    def transition(self, symbol: str, new_state: str) -> None:
        old = self._states.get(symbol, _SymbolState()).state
        self._states.setdefault(symbol, _SymbolState()).state = new_state
        logger.info("State %s: %s -> %s", symbol, old, new_state)

    def on_market_open(self) -> None:
        for sym in self.symbols:
            self._states.setdefault(sym, _SymbolState()).state = "COLLECTING_RANGE"
        logger.info("Market open -- collecting ranges for %d symbols", len(self.symbols))

    def on_bar(
        self,
        symbol: str,
        bar: dict,
        current_time: Optional[dtime] = None,
    ) -> Optional[ORTradeSignal]:
        st = self._states.get(symbol)
        if st is None:
            return None

        if st.state == "SESSION_DONE":
            return None

        if self._total_daily_pnl < 0 and self._account_equity > 0:
            if abs(self._total_daily_pnl) / self._account_equity > self.max_daily_loss_pct:
                self.transition(symbol, "SESSION_DONE")
                return None

        self.range_engine.add_bar(symbol, bar)
        self.breakout_detector.record_bar(symbol, bar)

        if st.state == "COLLECTING_RANGE":
            return self._handle_collecting(symbol, bar)
        elif st.state == "RANGE_ESTABLISHED":
            return self._handle_range_established(symbol, bar, current_time)
        elif st.state == "BREAKOUT_DETECTED":
            return self._handle_breakout_detected(symbol, bar)
        elif st.state == "WAITING_FOR_RETEST":
            return self._handle_waiting_retest(symbol, bar, current_time)

        return None

    def _handle_collecting(self, symbol: str, bar: dict) -> None:
        if self.range_engine.is_complete(symbol):
            rng = self.range_engine.get_range(symbol)
            if rng and rng.quality_score >= 0.2:
                self.transition(symbol, "RANGE_ESTABLISHED")

                idx_syms = ["SPY", "QQQ"]
                for idx in idx_syms:
                    idx_rng = self.range_engine.get_range(idx)
                    if idx_rng:
                        self.breakout_detector.set_correlation_range(idx, idx_rng)
            else:
                logger.info("Range quality too low for %s (%.2f), skipping",
                            symbol, rng.quality_score if rng else 0)
                self.transition(symbol, "SESSION_DONE")
        return None

    def _handle_range_established(
        self, symbol: str, bar: dict, current_time: Optional[dtime]
    ) -> None:
        if current_time and current_time >= self.session_cutoff:
            self.transition(symbol, "SESSION_DONE")
            return None

        pm = self._premarket.get(symbol, PreMarketContext(symbol=symbol))
        if not pm.tradeable:
            self.transition(symbol, "SESSION_DONE")
            return None

        rng = self.range_engine.get_range(symbol)
        if rng is None:
            return None

        htf_trend = pm.htf_15m_trend if pm.htf_15m_trend != "NEUTRAL" else pm.daily_trend

        breakout = self.breakout_detector.check(
            symbol, bar, rng,
            htf_trend=htf_trend,
            current_time=current_time,
        )

        if breakout is None:
            return None

        if breakout.conviction_score < self.min_conviction:
            return None

        if breakout.fake_breakout_probability > self.max_fake_prob:
            self.breakout_detector.record_failed_breakout(symbol, breakout.level_broken)
            return None

        st = self._states[symbol]
        st.breakout = breakout
        st.retest_bar_count = 0
        self.transition(symbol, "BREAKOUT_DETECTED")
        return None

    def _handle_breakout_detected(self, symbol: str, bar: dict) -> None:
        st = self._states[symbol]
        if st.breakout is None:
            self.transition(symbol, "SESSION_DONE")
            return None

        self.transition(symbol, "WAITING_FOR_RETEST")
        st.retest_bar_count = 0
        return None

    def _handle_waiting_retest(
        self, symbol: str, bar: dict, current_time: Optional[dtime]
    ) -> Optional[ORTradeSignal]:
        st = self._states[symbol]
        st.retest_bar_count += 1

        if st.retest_bar_count > self.max_retest_candles:
            self.transition(symbol, "SESSION_DONE")
            return None

        if current_time and current_time >= self.session_cutoff:
            self.transition(symbol, "SESSION_DONE")
            return None

        if st.breakout is None:
            self.transition(symbol, "SESSION_DONE")
            return None

        retested = self.breakout_detector.check_retest(
            symbol, bar,
            level=st.breakout.level_broken,
            direction=st.breakout.direction,
            proximity_pct=self.retest_proximity_pct,
        )

        if not retested:
            return None

        confirmed = self.breakout_detector.check_confirmation(
            symbol, bar,
            direction=st.breakout.direction,
            level=st.breakout.level_broken,
        )

        if not confirmed:
            return None

        if self._open_positions >= self.max_positions:
            self.transition(symbol, "SESSION_DONE")
            return None

        total_trades = sum(s.trades_today for s in self._states.values())
        if total_trades >= self.max_daily_trades:
            self.transition(symbol, "SESSION_DONE")
            return None

        signal = self._run_agent_decision(symbol, bar, st.breakout, current_time)
        if signal:
            st.trades_today += 1
            st.in_position = True
            self.transition(symbol, "IN_TRADE")
        else:
            self.transition(symbol, "SESSION_DONE")

        return signal

    def _run_agent_decision(
        self,
        symbol: str,
        bar: dict,
        breakout: BreakoutSignal,
        current_time: Optional[dtime],
    ) -> Optional[ORTradeSignal]:
        pm = self._premarket.get(symbol, PreMarketContext(symbol=symbol))

        recent_bars = self.range_engine.get_recent_bars(symbol, 5)
        vols = [b.get("volume", 0) for b in recent_bars]
        retest_vol_declining = len(vols) >= 3 and all(
            vols[i] <= vols[i - 1] for i in range(1, len(vols))
        )

        extra = {
            "breakout_conviction": breakout.conviction_score,
            "fake_breakout_prob": breakout.fake_breakout_probability,
            "breakout_direction": breakout.direction,
            "htf_trend": pm.htf_15m_trend if pm.htf_15m_trend != "NEUTRAL" else pm.daily_trend,
            "htf_trend_strength": max(pm.htf_15m_trend_strength, pm.daily_trend_strength),
            "volume_surge_ratio": breakout.volume_surge_ratio,
            "retest_volume_declining": retest_vol_declining,
            "macro_regime": pm.macro_regime,
            "intraday_regime": "unknown",
            "correlation_confirmed": breakout.correlation_confirmed,
            "trapped_trader_score": breakout.trapped_trader_score,
            "current_time": current_time,
        }

        ctx = AgentContext(
            symbol=symbol,
            ts=datetime.utcnow(),
            price=bar["close"],
            position={"qty": 0},
            portfolio={"equity": self._account_equity},
            extra=extra,
        )

        decision = self.agent_brain.decide(ctx)

        adj_conf = decision.fused_conf * pm.confidence_multiplier
        if decision.final_action == "HOLD" or adj_conf < self.min_confidence:
            logger.info(
                "Agents rejected %s: action=%s conf=%.2f (adj=%.2f) conflict=%.2f",
                symbol, decision.final_action, decision.fused_conf, adj_conf, decision.conflict_score,
            )
            return None

        rng = self.range_engine.get_range(symbol)
        signal = self._build_signal(symbol, bar, breakout, decision, pm, rng, adj_conf)
        return signal

    def _build_signal(
        self,
        symbol: str,
        bar: dict,
        breakout: BreakoutSignal,
        decision: FusedDecision,
        pm: PreMarketContext,
        rng: Optional[OpeningRange],
        adj_conf: float,
    ) -> ORTradeSignal:
        entry = bar["close"]
        direction = breakout.direction

        if direction == "LONG":
            stop = breakout.level_broken * (1 - self.stop_buffer_pct)
        else:
            stop = breakout.level_broken * (1 + self.stop_buffer_pct)

        risk_per_share = abs(entry - stop)
        if risk_per_share <= 0:
            risk_per_share = entry * 0.005

        t1 = entry + risk_per_share if direction == "LONG" else entry - risk_per_share
        t2 = entry + risk_per_share * 1.5 if direction == "LONG" else entry - risk_per_share * 1.5
        t3 = entry + risk_per_share * self.risk_reward_ratio if direction == "LONG" else entry - risk_per_share * self.risk_reward_ratio

        grade = self._compute_grade(breakout, pm, adj_conf)

        position_size = self._compute_position_size(
            risk_per_share, grade, pm.macro_regime
        )

        risk_amount = risk_per_share * position_size

        reasons = [
            f"Breakout {direction} conviction={breakout.conviction_score:.2f}",
            f"HTF trend={pm.htf_15m_trend} ({pm.htf_15m_trend_strength:.2f})",
            f"Regime={pm.macro_regime} VIX={pm.vix_level:.1f}",
            f"Agent conf={adj_conf:.2f} conflict={decision.conflict_score:.2f}",
            f"Grade={grade}",
        ]

        return ORTradeSignal(
            symbol=symbol,
            direction=direction,
            entry_price=entry,
            stop_loss=stop,
            take_profit_t1=t1,
            take_profit_t2=t2,
            take_profit_t3=t3,
            risk_amount=risk_amount,
            position_size=position_size,
            confidence=adj_conf,
            setup_grade=grade,
            reasons=reasons,
            agent_decision=decision,
            premarket_ctx=pm,
            breakout_signal=breakout,
            opening_range=rng,
        )

    def _compute_grade(
        self, breakout: BreakoutSignal, pm: PreMarketContext, conf: float
    ) -> str:
        score = 0

        if breakout.conviction_score >= 0.6:
            score += 2
        elif breakout.conviction_score >= 0.4:
            score += 1

        htf_aligned = (
            (breakout.direction == "LONG" and pm.htf_15m_trend == "BULLISH")
            or (breakout.direction == "SHORT" and pm.htf_15m_trend == "BEARISH")
        )
        if htf_aligned:
            score += 2

        if breakout.volume_surge_ratio >= 1.5:
            score += 1

        if breakout.correlation_confirmed:
            score += 1

        if conf >= 0.7:
            score += 1

        if pm.macro_regime == "RISK_ON":
            score += 1

        if score >= 7:
            return "A"
        elif score >= 5:
            return "B"
        elif score >= 3:
            return "C"
        else:
            return "F"

    def _compute_position_size(
        self, risk_per_share: float, grade: str, regime: str
    ) -> float:
        if self._account_equity <= 0 or risk_per_share <= 0:
            return 1.0

        risk_dollar = self._account_equity * self.max_risk_per_trade_pct

        grade_mult = {"A": 1.0, "B": 0.75, "C": 0.50, "F": 0.0}.get(grade, 0.5)
        regime_mult = {"RISK_ON": 1.0, "NEUTRAL": 0.8, "RISK_OFF": 0.5}.get(regime, 0.8)

        adj_risk = risk_dollar * grade_mult * regime_mult
        shares = adj_risk / risk_per_share
        shares = max(1.0, round(shares))

        max_notional = self._account_equity * 0.25
        price_est = risk_per_share / self.stop_buffer_pct if self.stop_buffer_pct > 0 else 100
        max_shares = max_notional / price_est if price_est > 0 else shares
        shares = min(shares, max_shares)

        return max(1.0, round(shares))

    def record_trade_exit(
        self, symbol: str, pnl: float, exit_reason: str
    ) -> None:
        st = self._states.get(symbol)
        if st:
            st.daily_pnl += pnl
            st.in_position = False
        self._total_daily_pnl += pnl
        self._open_positions = max(0, self._open_positions - 1)

    def get_state(self, symbol: str) -> str:
        return self._states.get(symbol, _SymbolState()).state

    def get_daily_summary(self) -> Dict[str, Any]:
        total_trades = sum(s.trades_today for s in self._states.values())
        return {
            "total_trades": total_trades,
            "total_pnl": self._total_daily_pnl,
            "per_symbol": {
                sym: {
                    "trades": s.trades_today,
                    "pnl": s.daily_pnl,
                    "final_state": s.state,
                }
                for sym, s in self._states.items()
            },
        }
