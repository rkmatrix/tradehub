"""
Layer 3: Breakout Intelligence
Conviction scoring, fake breakout detection, correlation confirmation,
and trapped trader analysis for opening range breakouts.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from typing import Dict, List, Optional, Tuple

import numpy as np

from .range_engine import OpeningRange

logger = logging.getLogger(__name__)


@dataclass
class BreakoutSignal:
    """Result of breakout analysis on a single bar."""
    direction: str                 # "LONG" or "SHORT"
    level_broken: float
    close_beyond_level: float
    conviction_score: float        # 0.0 to 1.0
    fake_breakout_probability: float  # 0.0 to 1.0
    volume_surge_ratio: float
    correlation_confirmed: bool
    correlation_multiplier: float
    trapped_trader_score: float
    bar: dict
    timestamp: Optional[datetime] = None


class BreakoutDetector:
    """
    Analyses 1-minute bars against the established opening range to detect
    real breakouts and filter fake ones.
    """

    def __init__(self, config: dict):
        self.min_close_beyond_pct: float = config.get("min_breakout_close_pct", 0.001)
        self.require_strong_candle: bool = config.get("require_strong_candle", False)
        self.strong_candle_body_ratio: float = config.get("strong_candle_body_ratio", 0.6)

        self._recent_bars: Dict[str, List[dict]] = {}
        self._avg_volumes: Dict[str, float] = {}
        self._failed_breakout_levels: Dict[str, List[float]] = {}

        self._correlation_ranges: Dict[str, OpeningRange] = {}

        self.sector_map: Dict[str, str] = {
            "NVDA": "SMH", "AMD": "SMH", "TSM": "SMH",
            "TSLA": "XLY", "AMZN": "XLY",
            "AAPL": "XLK", "MSFT": "XLK", "GOOGL": "XLK", "META": "XLK",
        }

    def set_avg_volume(self, symbol: str, avg_vol: float) -> None:
        self._avg_volumes[symbol] = avg_vol

    def set_correlation_range(self, symbol: str, rng: OpeningRange) -> None:
        self._correlation_ranges[symbol] = rng

    def record_bar(self, symbol: str, bar: dict) -> None:
        self._recent_bars.setdefault(symbol, []).append(bar)
        if len(self._recent_bars[symbol]) > 50:
            self._recent_bars[symbol] = self._recent_bars[symbol][-50:]

    def record_failed_breakout(self, symbol: str, level: float) -> None:
        self._failed_breakout_levels.setdefault(symbol, []).append(level)

    def reset_daily(self, symbols: List[str]) -> None:
        for sym in symbols:
            self._recent_bars[sym] = []
            self._failed_breakout_levels[sym] = []

    def check(
        self,
        symbol: str,
        bar: dict,
        opening_range: OpeningRange,
        htf_trend: str = "NEUTRAL",
        current_time: Optional[dtime] = None,
    ) -> Optional[BreakoutSignal]:
        self.record_bar(symbol, bar)

        close = bar["close"]
        high = bar["high"]
        low = bar["low"]
        or_high = opening_range.high
        or_low = opening_range.low

        broke_above = close > or_high
        broke_below = close < or_low

        if not broke_above and not broke_below:
            return None

        if broke_above:
            direction = "LONG"
            level = or_high
            close_beyond = (close - or_high) / or_high if or_high > 0 else 0
        else:
            direction = "SHORT"
            level = or_low
            close_beyond = (or_low - close) / or_low if or_low > 0 else 0

        if close_beyond < self.min_close_beyond_pct:
            return None

        body = abs(close - bar["open"])
        candle_range = high - low if high > low else 1e-9
        body_ratio = body / candle_range

        if self.require_strong_candle and body_ratio < self.strong_candle_body_ratio:
            return None

        conviction = self._score_conviction(symbol, bar, close_beyond, body_ratio)
        fake_prob = self._score_fake_probability(
            symbol, bar, direction, level, close_beyond,
            body_ratio, htf_trend, current_time,
        )

        corr_confirmed, corr_mult = self._check_correlation(symbol, direction)

        trapped = self._score_trapped_traders(symbol, direction, level)

        signal = BreakoutSignal(
            direction=direction,
            level_broken=level,
            close_beyond_level=close_beyond,
            conviction_score=conviction,
            fake_breakout_probability=fake_prob,
            volume_surge_ratio=self._volume_surge(symbol, bar),
            correlation_confirmed=corr_confirmed,
            correlation_multiplier=corr_mult,
            trapped_trader_score=trapped,
            bar=bar,
            timestamp=datetime.utcnow(),
        )

        logger.info(
            "Breakout %s %s: conviction=%.2f fake_prob=%.2f corr=%s trapped=%.2f",
            symbol, direction, conviction, fake_prob, corr_confirmed, trapped,
        )
        return signal

    def _volume_surge(self, symbol: str, bar: dict) -> float:
        avg_vol = self._avg_volumes.get(symbol, 0)
        if avg_vol <= 0:
            return 1.0
        return bar.get("volume", 0) / avg_vol

    def _score_conviction(
        self,
        symbol: str,
        bar: dict,
        close_beyond: float,
        body_ratio: float,
    ) -> float:
        body_score = np.clip(body_ratio / 0.7, 0.0, 1.0)

        vol_surge = self._volume_surge(symbol, bar)
        vol_score = np.clip((vol_surge - 0.8) / 1.2, 0.0, 1.0)

        beyond_score = np.clip(close_beyond / 0.003, 0.0, 1.0)

        recent = self._recent_bars.get(symbol, [])
        if len(recent) >= 4:
            closes = [b["close"] for b in recent[-4:]]
            deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
            if all(d > 0 for d in deltas) or all(d < 0 for d in deltas):
                mom_score = 1.0
            elif sum(1 for d in deltas if d > 0) >= 2 or sum(1 for d in deltas if d < 0) >= 2:
                mom_score = 0.5
            else:
                mom_score = 0.0
        else:
            mom_score = 0.5

        bar_range = bar["high"] - bar["low"]
        prev_ranges = [
            b["high"] - b["low"]
            for b in recent[-4:-1]
            if b["high"] > b["low"]
        ] if len(recent) >= 4 else []
        if prev_ranges:
            avg_prev = np.mean(prev_ranges)
            expansion_score = np.clip((bar_range / avg_prev - 1.0) / 1.0, 0.0, 1.0) if avg_prev > 0 else 0.5
        else:
            expansion_score = 0.5

        conviction = (
            0.25 * body_score
            + 0.30 * vol_score
            + 0.20 * beyond_score
            + 0.15 * mom_score
            + 0.10 * expansion_score
        )
        return float(np.clip(conviction, 0.0, 1.0))

    def _score_fake_probability(
        self,
        symbol: str,
        bar: dict,
        direction: str,
        level: float,
        close_beyond: float,
        body_ratio: float,
        htf_trend: str,
        current_time: Optional[dtime],
    ) -> float:
        factors: List[float] = []

        vol_surge = self._volume_surge(symbol, bar)
        if vol_surge < 0.8:
            factors.append(0.8)
        elif vol_surge < 1.2:
            factors.append(0.3)
        else:
            factors.append(0.0)

        if close_beyond < 0.001:
            factors.append(0.7)
        elif close_beyond < 0.002:
            factors.append(0.3)
        else:
            factors.append(0.0)

        wick_past = (bar["high"] - level) if direction == "LONG" else (level - bar["low"])
        total_range = bar["high"] - bar["low"] if bar["high"] > bar["low"] else 1e-9
        wick_ratio = wick_past / total_range
        if wick_ratio > 0.6 and body_ratio < 0.3:
            factors.append(0.8)
        else:
            factors.append(0.0)

        counter_trend = (
            (direction == "LONG" and htf_trend == "BEARISH")
            or (direction == "SHORT" and htf_trend == "BULLISH")
        )
        factors.append(0.7 if counter_trend else 0.0)

        failed_levels = self._failed_breakout_levels.get(symbol, [])
        if any(abs(level - fl) / max(level, 1e-9) < 0.002 for fl in failed_levels):
            factors.append(0.6)
        else:
            factors.append(0.0)

        if current_time:
            reversal_start = dtime(10, 0)
            reversal_end = dtime(10, 10)
            if reversal_start <= current_time <= reversal_end:
                factors.append(0.5)
            else:
                factors.append(0.0)
        else:
            factors.append(0.0)

        weights = [0.25, 0.15, 0.20, 0.20, 0.10, 0.10]
        fake_prob = sum(f * w for f, w in zip(factors, weights))
        return float(np.clip(fake_prob, 0.0, 1.0))

    def _check_correlation(
        self,
        symbol: str,
        direction: str,
    ) -> Tuple[bool, float]:
        index_syms = ["SPY", "QQQ"]
        confirmations = 0
        divergences = 0

        for idx_sym in index_syms:
            idx_range = self._correlation_ranges.get(idx_sym)
            if not idx_range:
                continue
            idx_bars = self._recent_bars.get(idx_sym, [])
            if not idx_bars:
                continue
            last_close = idx_bars[-1]["close"]

            if direction == "LONG" and last_close > idx_range.high:
                confirmations += 1
            elif direction == "SHORT" and last_close < idx_range.low:
                confirmations += 1
            elif direction == "LONG" and last_close < idx_range.low:
                divergences += 1
            elif direction == "SHORT" and last_close > idx_range.high:
                divergences += 1

        sector_etf = self.sector_map.get(symbol)
        if sector_etf:
            sec_range = self._correlation_ranges.get(sector_etf)
            sec_bars = self._recent_bars.get(sector_etf, [])
            if sec_range and sec_bars:
                last_close = sec_bars[-1]["close"]
                if direction == "LONG" and last_close > sec_range.high:
                    confirmations += 1
                elif direction == "SHORT" and last_close < sec_range.low:
                    confirmations += 1
                elif direction == "LONG" and last_close < sec_range.low:
                    divergences += 1
                elif direction == "SHORT" and last_close > sec_range.high:
                    divergences += 1

        if divergences > 0:
            return False, 0.5
        if confirmations >= 2:
            return True, 1.2
        if confirmations == 1:
            return True, 1.1
        return False, 1.0

    def _score_trapped_traders(
        self,
        symbol: str,
        direction: str,
        level: float,
    ) -> float:
        recent = self._recent_bars.get(symbol, [])
        if len(recent) < 3:
            return 0.0

        bars_beyond = 0
        for bar in recent[-10:]:
            if direction == "LONG" and bar["close"] > level:
                bars_beyond += 1
            elif direction == "SHORT" and bar["close"] < level:
                bars_beyond += 1

        return float(np.clip(bars_beyond / 5.0, 0.0, 1.0))

    def check_retest(
        self,
        symbol: str,
        bar: dict,
        level: float,
        direction: str,
        proximity_pct: float = 0.002,
        require_rejection_wick: bool = True,
        min_rejection_wick_ratio: float = 0.4,
    ) -> bool:
        close = bar["close"]
        high = bar["high"]
        low = bar["low"]
        bar_open = bar["open"]

        distance = abs(close - level) / level if level > 0 else 999
        touched = distance <= proximity_pct

        if direction == "LONG":
            price_near = low <= level * (1 + proximity_pct) and close > level
        else:
            price_near = high >= level * (1 - proximity_pct) and close < level

        if not (touched or price_near):
            return False

        if require_rejection_wick:
            candle_range = high - low if high > low else 1e-9
            if direction == "LONG":
                lower_wick = min(bar_open, close) - low
                wick_ratio = lower_wick / candle_range
            else:
                upper_wick = high - max(bar_open, close)
                wick_ratio = upper_wick / candle_range

            if wick_ratio < min_rejection_wick_ratio:
                return False

        return True

    def check_confirmation(
        self,
        symbol: str,
        bar: dict,
        direction: str,
        level: float,
    ) -> bool:
        close = bar["close"]
        bar_open = bar["open"]

        if direction == "LONG":
            return close > bar_open and close > level
        else:
            return close < bar_open and close < level
