"""
Layer 6: Intelligent Exit Management for Opening Range Strategy
Multi-tier scale-out, momentum decay, time-decay, reversal detection.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class ExitTier:
    """Definition of a single exit tier."""
    tier_id: int
    pct_of_position: float   # fraction of total position (e.g., 0.40)
    target_r_multiple: float  # exit at this R-multiple (e.g., 1.0)
    is_trailing: bool = False
    hit: bool = False
    exit_price: Optional[float] = None


@dataclass
class PositionExitTracker:
    """Tracks exit state for one open position."""
    symbol: str
    direction: str          # "LONG" or "SHORT"
    entry_price: float
    stop_loss: float
    risk_per_share: float
    total_shares: float
    remaining_shares: float
    tiers: List[ExitTier] = field(default_factory=list)

    highest_price: float = 0.0
    lowest_price: float = float("inf")
    trailing_stop: Optional[float] = None
    breakeven_triggered: bool = False
    bars_since_entry: int = 0
    entry_time: Optional[datetime] = None

    peak_momentum: float = 0.0
    recent_bar_sizes: List[float] = field(default_factory=list)
    recent_volumes: List[float] = field(default_factory=list)


@dataclass
class ExitAction:
    """An exit action to execute."""
    symbol: str
    action_type: str        # "PARTIAL_EXIT", "FULL_EXIT", "MOVE_STOP", "TIGHTEN_TRAIL"
    shares_to_close: float
    exit_price: float
    reason: str
    tier_id: Optional[int] = None
    new_stop: Optional[float] = None


class SmartExitManager:
    """
    Intelligent exit management with multi-tier scale-out, momentum
    decay detection, time-decay model, and reversal detection.
    """

    def __init__(self, config: dict):
        self.tier1_pct: float = config.get("exit_tier1_pct", 0.40)
        self.tier1_r: float = config.get("exit_tier1_r", 1.0)
        self.tier2_pct: float = config.get("exit_tier2_pct", 0.30)
        self.tier2_r: float = config.get("exit_tier2_r", 1.5)
        self.tier3_pct: float = config.get("exit_tier3_pct", 0.30)

        self.trailing_atr_mult: float = config.get("trailing_atr_multiplier", 2.0)
        self.trailing_pct: float = config.get("trailing_stop_pct", 0.01)

        self.time_decay_warn_bars: int = config.get("time_decay_warn_bars", 15)
        self.time_decay_be_bars: int = config.get("time_decay_breakeven_bars", 30)
        self.time_decay_exit_bars: int = config.get("time_decay_exit_bars", 45)

        self.max_hold_bars: int = config.get("max_hold_bars", 60)

        self._positions: Dict[str, PositionExitTracker] = {}

    def open_position(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        total_shares: float,
        entry_time: Optional[datetime] = None,
    ) -> PositionExitTracker:
        risk = abs(entry_price - stop_loss)
        if risk <= 0:
            risk = entry_price * 0.005

        tier1_shares = round(total_shares * self.tier1_pct)
        tier2_shares = round(total_shares * self.tier2_pct)
        tier3_shares = total_shares - tier1_shares - tier2_shares

        if direction == "LONG":
            t1_target = entry_price + risk * self.tier1_r
            t2_target = entry_price + risk * self.tier2_r
        else:
            t1_target = entry_price - risk * self.tier1_r
            t2_target = entry_price - risk * self.tier2_r

        tiers = [
            ExitTier(tier_id=1, pct_of_position=self.tier1_pct,
                     target_r_multiple=self.tier1_r),
            ExitTier(tier_id=2, pct_of_position=self.tier2_pct,
                     target_r_multiple=self.tier2_r),
            ExitTier(tier_id=3, pct_of_position=self.tier3_pct,
                     target_r_multiple=0, is_trailing=True),
        ]

        tracker = PositionExitTracker(
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            risk_per_share=risk,
            total_shares=total_shares,
            remaining_shares=total_shares,
            tiers=tiers,
            highest_price=entry_price,
            lowest_price=entry_price,
            entry_time=entry_time or datetime.utcnow(),
        )

        self._positions[symbol] = tracker
        logger.info(
            "Exit tracker opened %s %s: entry=%.2f stop=%.2f risk=%.2f shares=%.0f T1=%.2f T2=%.2f",
            symbol, direction, entry_price, stop_loss, risk, total_shares, t1_target, t2_target,
        )
        return tracker

    def check_exits(
        self,
        symbol: str,
        bar: dict,
        session_vwap: float = 0.0,
        atr: float = 0.0,
    ) -> List[ExitAction]:
        pos = self._positions.get(symbol)
        if pos is None:
            return []

        actions: List[ExitAction] = []
        close = bar["close"]
        high = bar["high"]
        low = bar["low"]

        pos.bars_since_entry += 1

        if pos.direction == "LONG":
            pos.highest_price = max(pos.highest_price, high)
        else:
            pos.lowest_price = min(pos.lowest_price, low)

        bar_size = high - low
        pos.recent_bar_sizes.append(bar_size)
        if len(pos.recent_bar_sizes) > 10:
            pos.recent_bar_sizes = pos.recent_bar_sizes[-10:]
        pos.recent_volumes.append(bar.get("volume", 0))
        if len(pos.recent_volumes) > 10:
            pos.recent_volumes = pos.recent_volumes[-10:]

        stop_action = self._check_stop_loss(pos, bar)
        if stop_action:
            actions.append(stop_action)
            self._close_position(symbol)
            return actions

        tier_actions = self._check_tier_targets(pos, bar)
        actions.extend(tier_actions)

        trail_action = self._check_trailing_stop(pos, bar, atr)
        if trail_action:
            actions.append(trail_action)
            if pos.remaining_shares <= 0:
                self._close_position(symbol)
            return actions

        time_action = self._check_time_decay(pos, bar)
        if time_action:
            actions.append(time_action)

        reversal_action = self._check_reversal(pos, bar)
        if reversal_action:
            actions.append(reversal_action)
            self._close_position(symbol)
            return actions

        if pos.bars_since_entry >= self.max_hold_bars and pos.remaining_shares > 0:
            actions.append(ExitAction(
                symbol=symbol,
                action_type="FULL_EXIT",
                shares_to_close=pos.remaining_shares,
                exit_price=close,
                reason=f"Max hold time reached ({self.max_hold_bars} bars)",
            ))
            self._close_position(symbol)

        return actions

    def _check_stop_loss(self, pos: PositionExitTracker, bar: dict) -> Optional[ExitAction]:
        if pos.direction == "LONG" and bar["low"] <= pos.stop_loss:
            return ExitAction(
                symbol=pos.symbol,
                action_type="FULL_EXIT",
                shares_to_close=pos.remaining_shares,
                exit_price=pos.stop_loss,
                reason="Stop loss hit",
            )
        elif pos.direction == "SHORT" and bar["high"] >= pos.stop_loss:
            return ExitAction(
                symbol=pos.symbol,
                action_type="FULL_EXIT",
                shares_to_close=pos.remaining_shares,
                exit_price=pos.stop_loss,
                reason="Stop loss hit",
            )
        return None

    def _check_tier_targets(
        self, pos: PositionExitTracker, bar: dict
    ) -> List[ExitAction]:
        actions = []
        close = bar["close"]

        for tier in pos.tiers:
            if tier.hit or tier.is_trailing:
                continue

            if pos.direction == "LONG":
                target = pos.entry_price + pos.risk_per_share * tier.target_r_multiple
                hit = close >= target
            else:
                target = pos.entry_price - pos.risk_per_share * tier.target_r_multiple
                hit = close <= target

            if hit:
                shares = round(pos.total_shares * tier.pct_of_position)
                shares = min(shares, pos.remaining_shares)
                if shares <= 0:
                    continue

                tier.hit = True
                tier.exit_price = close
                pos.remaining_shares -= shares

                actions.append(ExitAction(
                    symbol=pos.symbol,
                    action_type="PARTIAL_EXIT",
                    shares_to_close=shares,
                    exit_price=close,
                    reason=f"Tier {tier.tier_id} target hit ({tier.target_r_multiple}R)",
                    tier_id=tier.tier_id,
                ))

                if tier.tier_id == 1 and not pos.breakeven_triggered:
                    pos.breakeven_triggered = True
                    pos.stop_loss = pos.entry_price
                    actions.append(ExitAction(
                        symbol=pos.symbol,
                        action_type="MOVE_STOP",
                        shares_to_close=0,
                        exit_price=pos.entry_price,
                        reason="Stop moved to breakeven after Tier 1",
                        new_stop=pos.entry_price,
                    ))

        return actions

    def _check_trailing_stop(
        self, pos: PositionExitTracker, bar: dict, atr: float
    ) -> Optional[ExitAction]:
        if not any(t.is_trailing and not t.hit for t in pos.tiers):
            return None

        if not pos.breakeven_triggered:
            return None

        trail_dist = atr * self.trailing_atr_mult if atr > 0 else pos.entry_price * self.trailing_pct

        if pos.direction == "LONG":
            new_trail = pos.highest_price - trail_dist
            if pos.trailing_stop is None or new_trail > pos.trailing_stop:
                pos.trailing_stop = new_trail

            if bar["low"] <= pos.trailing_stop:
                trailing_tier = next((t for t in pos.tiers if t.is_trailing and not t.hit), None)
                if trailing_tier:
                    trailing_tier.hit = True
                    shares = pos.remaining_shares
                    pos.remaining_shares = 0
                    return ExitAction(
                        symbol=pos.symbol,
                        action_type="PARTIAL_EXIT",
                        shares_to_close=shares,
                        exit_price=pos.trailing_stop,
                        reason=f"Trailing stop hit at {pos.trailing_stop:.2f}",
                        tier_id=3,
                    )
        else:
            new_trail = pos.lowest_price + trail_dist
            if pos.trailing_stop is None or new_trail < pos.trailing_stop:
                pos.trailing_stop = new_trail

            if bar["high"] >= pos.trailing_stop:
                trailing_tier = next((t for t in pos.tiers if t.is_trailing and not t.hit), None)
                if trailing_tier:
                    trailing_tier.hit = True
                    shares = pos.remaining_shares
                    pos.remaining_shares = 0
                    return ExitAction(
                        symbol=pos.symbol,
                        action_type="PARTIAL_EXIT",
                        shares_to_close=shares,
                        exit_price=pos.trailing_stop,
                        reason=f"Trailing stop hit at {pos.trailing_stop:.2f}",
                        tier_id=3,
                    )

        return None

    def _check_time_decay(
        self, pos: PositionExitTracker, bar: dict
    ) -> Optional[ExitAction]:
        bars = pos.bars_since_entry

        unrealized_r = self._current_r(pos, bar["close"])

        if bars >= self.time_decay_exit_bars and unrealized_r < 1.0:
            shares = pos.remaining_shares
            pos.remaining_shares = 0
            return ExitAction(
                symbol=pos.symbol,
                action_type="FULL_EXIT",
                shares_to_close=shares,
                exit_price=bar["close"],
                reason=f"Time decay exit: {bars} bars, only {unrealized_r:.1f}R",
            )

        if bars >= self.time_decay_be_bars and not pos.breakeven_triggered:
            pos.stop_loss = pos.entry_price
            pos.breakeven_triggered = True
            return ExitAction(
                symbol=pos.symbol,
                action_type="MOVE_STOP",
                shares_to_close=0,
                exit_price=pos.entry_price,
                reason=f"Time decay: moved stop to breakeven at {bars} bars",
                new_stop=pos.entry_price,
            )

        return None

    def _check_reversal(
        self, pos: PositionExitTracker, bar: dict
    ) -> Optional[ExitAction]:
        close = bar["close"]
        vol = bar.get("volume", 0)

        avg_vol = np.mean(pos.recent_volumes) if pos.recent_volumes else vol
        vol_spike = vol > avg_vol * 2.0 if avg_vol > 0 else False

        if pos.direction == "LONG" and close < bar["open"] and vol_spike:
            body = bar["open"] - close
            avg_bar = np.mean(pos.recent_bar_sizes) if pos.recent_bar_sizes else body
            if body > avg_bar * 1.5 and avg_bar > 0:
                return ExitAction(
                    symbol=pos.symbol,
                    action_type="FULL_EXIT",
                    shares_to_close=pos.remaining_shares,
                    exit_price=close,
                    reason="Reversal detected: large bearish candle with 2x volume",
                )

        if pos.direction == "SHORT" and close > bar["open"] and vol_spike:
            body = close - bar["open"]
            avg_bar = np.mean(pos.recent_bar_sizes) if pos.recent_bar_sizes else body
            if body > avg_bar * 1.5 and avg_bar > 0:
                return ExitAction(
                    symbol=pos.symbol,
                    action_type="FULL_EXIT",
                    shares_to_close=pos.remaining_shares,
                    exit_price=close,
                    reason="Reversal detected: large bullish candle with 2x volume",
                )

        return None

    def _current_r(self, pos: PositionExitTracker, current_price: float) -> float:
        if pos.risk_per_share <= 0:
            return 0.0
        if pos.direction == "LONG":
            return (current_price - pos.entry_price) / pos.risk_per_share
        else:
            return (pos.entry_price - current_price) / pos.risk_per_share

    def _close_position(self, symbol: str) -> None:
        if symbol in self._positions:
            del self._positions[symbol]

    def has_position(self, symbol: str) -> bool:
        return symbol in self._positions

    def get_position(self, symbol: str) -> Optional[PositionExitTracker]:
        return self._positions.get(symbol)

    def get_all_positions(self) -> Dict[str, PositionExitTracker]:
        return dict(self._positions)

    def close_all(self, current_prices: Dict[str, float]) -> List[ExitAction]:
        actions = []
        for sym, pos in list(self._positions.items()):
            price = current_prices.get(sym, pos.entry_price)
            actions.append(ExitAction(
                symbol=sym,
                action_type="FULL_EXIT",
                shares_to_close=pos.remaining_shares,
                exit_price=price,
                reason="Force close all positions",
            ))
            self._close_position(sym)
        return actions
