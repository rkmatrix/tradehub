"""
Layer 4: Multi-Agent Decision System for Opening Range Strategy
Six specialized agents that plug into the existing MultiAgentBrain.
"""
from __future__ import annotations

import logging
from datetime import time as dtime
from typing import Any, Dict, Optional

from ai.agents.base_agent import AgentContext, BaseAgent
from ai.agents.votes import AgentVote

logger = logging.getLogger(__name__)


class ORBreakoutAgent(BaseAgent):
    """
    Core opening range breakout agent (weight: 0.30).
    Votes based on breakout conviction and fake probability.
    Expects ctx.extra: breakout_conviction, fake_breakout_prob, breakout_direction
    """

    def __init__(self, weight: float = 0.30, **kw: Any) -> None:
        super().__init__(
            "or_breakout", agent_type="signal", name="ORBreakoutAgent", weight=weight, **kw
        )

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        conviction = float(ctx.extra.get("breakout_conviction", 0.0))
        fake_prob = float(ctx.extra.get("fake_breakout_prob", 1.0))
        direction = ctx.extra.get("breakout_direction", "")

        net_conviction = conviction * (1.0 - fake_prob)

        if direction == "LONG" and net_conviction > 0.1:
            action = "BUY"
        elif direction == "SHORT" and net_conviction > 0.1:
            action = "SELL"
        else:
            action = "HOLD"

        confidence = min(1.0, max(0.0, net_conviction))

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=confidence,
            weight=self.weight,
            reason=f"conviction={conviction:.2f} fake={fake_prob:.2f} net={net_conviction:.2f}",
            meta={"conviction": conviction, "fake_prob": fake_prob},
        )


class TrendAlignmentAgent(BaseAgent):
    """
    Higher-timeframe trend alignment agent (weight: 0.25).
    Strongly favors trades in the direction of the 15m/daily trend.
    Expects ctx.extra: htf_trend, htf_trend_strength, breakout_direction
    """

    def __init__(self, weight: float = 0.25, **kw: Any) -> None:
        super().__init__(
            "or_trend", agent_type="signal", name="TrendAlignmentAgent", weight=weight, **kw
        )

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        htf_trend = ctx.extra.get("htf_trend", "NEUTRAL")
        trend_strength = float(ctx.extra.get("htf_trend_strength", 0.0))
        direction = ctx.extra.get("breakout_direction", "")

        aligned = (
            (direction == "LONG" and htf_trend == "BULLISH")
            or (direction == "SHORT" and htf_trend == "BEARISH")
        )
        counter = (
            (direction == "LONG" and htf_trend == "BEARISH")
            or (direction == "SHORT" and htf_trend == "BULLISH")
        )

        if aligned:
            if direction == "LONG":
                action = "BUY"
            else:
                action = "SELL"
            confidence = min(1.0, 0.5 + trend_strength * 0.5)
        elif counter:
            action = "HOLD"
            confidence = min(1.0, 0.3 + trend_strength * 0.5)
        elif htf_trend == "NEUTRAL":
            if direction == "LONG":
                action = "BUY"
            elif direction == "SHORT":
                action = "SELL"
            else:
                action = "HOLD"
            confidence = 0.4
        else:
            action = "HOLD"
            confidence = 0.3

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=confidence,
            weight=self.weight,
            reason=f"trend={htf_trend} strength={trend_strength:.2f} aligned={aligned}",
            meta={"htf_trend": htf_trend, "aligned": aligned, "counter": counter},
        )


class VolumeIntelligenceAgent(BaseAgent):
    """
    Volume pattern analysis agent (weight: 0.20).
    Confirms breakouts with volume surge and healthy retest volume patterns.
    Expects ctx.extra: volume_surge_ratio, breakout_direction, retest_volume_declining
    """

    def __init__(self, weight: float = 0.20, **kw: Any) -> None:
        super().__init__(
            "or_volume", agent_type="signal", name="VolumeIntelligenceAgent", weight=weight, **kw
        )

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        vol_surge = float(ctx.extra.get("volume_surge_ratio", 1.0))
        direction = ctx.extra.get("breakout_direction", "")
        retest_declining = ctx.extra.get("retest_volume_declining", False)

        if vol_surge >= 1.5:
            vol_score = 1.0
        elif vol_surge >= 1.0:
            vol_score = 0.6
        elif vol_surge >= 0.8:
            vol_score = 0.3
        else:
            vol_score = 0.0

        if retest_declining:
            vol_score = min(1.0, vol_score + 0.2)

        if vol_score >= 0.5 and direction:
            action = "BUY" if direction == "LONG" else "SELL"
            confidence = vol_score
        elif vol_score < 0.3:
            action = "HOLD"
            confidence = 0.6
        else:
            action = "HOLD"
            confidence = 0.3

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=confidence,
            weight=self.weight,
            reason=f"vol_surge={vol_surge:.2f} declining_retest={retest_declining} score={vol_score:.2f}",
            meta={"volume_surge_ratio": vol_surge, "vol_score": vol_score},
        )


class RegimeFilterAgent(BaseAgent):
    """
    Market regime filter agent (weight: 0.10).
    Votes HOLD in hostile regimes to preserve capital.
    Expects ctx.extra: macro_regime, intraday_regime, breakout_direction
    """

    HOSTILE_REGIMES = {"chaos", "extreme_vol"}

    def __init__(self, weight: float = 0.10, **kw: Any) -> None:
        super().__init__(
            "or_regime", agent_type="risk", name="RegimeFilterAgent", weight=weight, **kw
        )

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        macro = ctx.extra.get("macro_regime", "NEUTRAL")
        intraday = ctx.extra.get("intraday_regime", "unknown")
        direction = ctx.extra.get("breakout_direction", "")

        if macro == "RISK_OFF" or intraday in self.HOSTILE_REGIMES:
            return AgentVote(
                agent_id=self.agent_id,
                agent_type=self.agent_type,
                symbol=ctx.symbol,
                action="HOLD",
                confidence=0.85,
                weight=self.weight,
                reason=f"Hostile regime: macro={macro} intraday={intraday}",
                meta={"macro_regime": macro, "intraday_regime": intraday},
            )

        if macro == "RISK_ON":
            regime_conf = 0.7
        else:
            regime_conf = 0.5

        if direction == "LONG":
            action = "BUY"
        elif direction == "SHORT":
            action = "SELL"
        else:
            action = "HOLD"

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=regime_conf,
            weight=self.weight,
            reason=f"Regime acceptable: macro={macro} intraday={intraday}",
            meta={"macro_regime": macro, "intraday_regime": intraday},
        )


class AntiTrapAgent(BaseAgent):
    """
    Dedicated fake breakout detector (weight: 0.10).
    Overrides to HOLD when fake probability is high.
    Expects ctx.extra: fake_breakout_prob, correlation_confirmed, trapped_trader_score
    """

    def __init__(self, weight: float = 0.10, fake_threshold: float = 0.55, **kw: Any) -> None:
        super().__init__(
            "or_antitrap", agent_type="risk", name="AntiTrapAgent", weight=weight, **kw
        )
        self.fake_threshold = fake_threshold

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        fake_prob = float(ctx.extra.get("fake_breakout_prob", 0.5))
        corr_confirmed = ctx.extra.get("correlation_confirmed", False)
        trapped = float(ctx.extra.get("trapped_trader_score", 0.0))
        direction = ctx.extra.get("breakout_direction", "")

        if fake_prob > self.fake_threshold:
            return AgentVote(
                agent_id=self.agent_id,
                agent_type=self.agent_type,
                symbol=ctx.symbol,
                action="HOLD",
                confidence=min(1.0, fake_prob),
                weight=self.weight,
                reason=f"Fake breakout likely: {fake_prob:.2f} > {self.fake_threshold}",
                meta={"fake_prob": fake_prob, "corr_confirmed": corr_confirmed},
            )

        safety_score = 1.0 - fake_prob
        if corr_confirmed:
            safety_score = min(1.0, safety_score + 0.15)
        if trapped > 0.3:
            safety_score = min(1.0, safety_score + 0.1)

        if direction == "LONG":
            action = "BUY"
        elif direction == "SHORT":
            action = "SELL"
        else:
            action = "HOLD"

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=safety_score,
            weight=self.weight,
            reason=f"Breakout appears genuine: fake={fake_prob:.2f} corr={corr_confirmed} trapped={trapped:.2f}",
            meta={"fake_prob": fake_prob, "safety_score": safety_score},
        )


class SessionTimingAgent(BaseAgent):
    """
    Time-of-day probability agent (weight: 0.05).
    Assigns confidence based on historical session quality windows.
    Expects ctx.extra: current_time (datetime.time), breakout_direction
    """

    TIME_WINDOWS = [
        (dtime(9, 30), dtime(9, 45), 0.5, "opening_chaos"),
        (dtime(9, 45), dtime(10, 15), 0.9, "prime_window"),
        (dtime(10, 15), dtime(10, 30), 0.7, "good_window"),
        (dtime(10, 30), dtime(11, 0), 0.5, "acceptable"),
        (dtime(11, 0), dtime(16, 0), 0.1, "past_cutoff"),
    ]

    def __init__(self, weight: float = 0.05, **kw: Any) -> None:
        super().__init__(
            "or_timing", agent_type="signal", name="SessionTimingAgent", weight=weight, **kw
        )

    def get_vote(self, ctx: AgentContext) -> AgentVote:
        current_time = ctx.extra.get("current_time")
        direction = ctx.extra.get("breakout_direction", "")

        if current_time is None:
            current_time = dtime(10, 0)

        if isinstance(current_time, str):
            parts = current_time.split(":")
            current_time = dtime(int(parts[0]), int(parts[1]))

        time_score = 0.3
        window_name = "unknown"
        for start, end, score, name in self.TIME_WINDOWS:
            if start <= current_time < end:
                time_score = score
                window_name = name
                break

        if time_score <= 0.2:
            action = "HOLD"
            confidence = 0.8
            reason = f"Past trading cutoff: {window_name}"
        else:
            if direction == "LONG":
                action = "BUY"
            elif direction == "SHORT":
                action = "SELL"
            else:
                action = "HOLD"
            confidence = time_score
            reason = f"Session window: {window_name} score={time_score:.2f}"

        return AgentVote(
            agent_id=self.agent_id,
            agent_type=self.agent_type,
            symbol=ctx.symbol,
            action=action,
            confidence=confidence,
            weight=self.weight,
            reason=reason,
            meta={"time_score": time_score, "window": window_name},
        )


def create_or_agent_brain(config: dict = None):
    """Factory to create a MultiAgentBrain with all 6 OR agents."""
    from ai.agents.multi_agent_brain import MultiAgentBrain

    cfg = config or {}
    agent_cfg = cfg.get("agents", {})

    brain = MultiAgentBrain(
        conflict_threshold=cfg.get("conflict_threshold", 0.6),
        risk_hold_override=cfg.get("risk_hold_override", True),
    )

    brain.register_many([
        ORBreakoutAgent(weight=agent_cfg.get("or_breakout_weight", 0.30)),
        TrendAlignmentAgent(weight=agent_cfg.get("or_trend_weight", 0.25)),
        VolumeIntelligenceAgent(weight=agent_cfg.get("or_volume_weight", 0.20)),
        RegimeFilterAgent(weight=agent_cfg.get("or_regime_weight", 0.10)),
        AntiTrapAgent(
            weight=agent_cfg.get("or_antitrap_weight", 0.10),
            fake_threshold=cfg.get("max_fake_prob", 0.55),
        ),
        SessionTimingAgent(weight=agent_cfg.get("or_timing_weight", 0.05)),
    ])

    return brain
