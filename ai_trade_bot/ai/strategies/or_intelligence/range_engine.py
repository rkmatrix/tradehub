"""
Layer 2: Multi-Timeframe Opening Range Engine
Builds 1m/5m/15m opening ranges from streaming 1-minute bars,
scores range quality, calculates session VWAP.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class OpeningRange:
    """Represents a completed opening range for a single timeframe."""
    timeframe: str
    high: float
    low: float
    open_price: float
    close_price: float
    range_size: float
    body_size: float
    body_ratio: float
    volume: float
    volume_ratio: float
    atr_ratio: float
    quality_score: float
    direction_bias: str  # "BULLISH", "BEARISH", "NEUTRAL"
    vwap: float
    established_at: Optional[datetime] = None

    @property
    def midpoint(self) -> float:
        return (self.high + self.low) / 2.0


@dataclass
class _BarAccumulator:
    """Internal helper to aggregate 1-min bars into a range."""
    bars: List[dict] = field(default_factory=list)
    target_bars: int = 5
    high: float = -np.inf
    low: float = np.inf
    open_price: float = 0.0
    close_price: float = 0.0
    total_volume: float = 0.0
    cum_pv: float = 0.0
    cum_vol: float = 0.0


class RangeEngine:
    """
    Builds and scores opening ranges on multiple timeframes (1m, 5m, 15m)
    from streaming 1-minute bars.
    """

    TIMEFRAMES = {"1m": 1, "5m": 5, "15m": 15}

    def __init__(self, config: dict):
        self.primary_tf: str = config.get("primary_timeframe", "5m")
        self.avg_volume_lookback: int = config.get("avg_volume_lookback", 20)
        self.daily_atr: Dict[str, float] = {}
        self.avg_volumes: Dict[str, float] = {}
        self.overnight_ranges: Dict[str, dict] = {}

        self._accumulators: Dict[str, Dict[str, _BarAccumulator]] = {}
        self._completed: Dict[str, Dict[str, OpeningRange]] = {}
        self._session_bars: Dict[str, List[dict]] = {}
        self._session_cum_pv: Dict[str, float] = {}
        self._session_cum_vol: Dict[str, float] = {}

    def set_reference_data(
        self,
        symbol: str,
        daily_atr: float,
        avg_volume: float,
        overnight_range: Optional[dict] = None,
    ) -> None:
        self.daily_atr[symbol] = daily_atr
        self.avg_volumes[symbol] = avg_volume
        if overnight_range:
            self.overnight_ranges[symbol] = overnight_range

    def reset_daily(self, symbols: List[str]) -> None:
        for sym in symbols:
            self._accumulators[sym] = {
                tf: _BarAccumulator(target_bars=n)
                for tf, n in self.TIMEFRAMES.items()
            }
            self._completed[sym] = {}
            self._session_bars[sym] = []
            self._session_cum_pv[sym] = 0.0
            self._session_cum_vol[sym] = 0.0

    def add_bar(self, symbol: str, bar: dict) -> None:
        if symbol not in self._accumulators:
            return

        self._session_bars.setdefault(symbol, []).append(bar)
        typical = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        vol = bar.get("volume", 0)
        self._session_cum_pv[symbol] = self._session_cum_pv.get(symbol, 0) + typical * vol
        self._session_cum_vol[symbol] = self._session_cum_vol.get(symbol, 0) + vol

        for tf, acc in self._accumulators[symbol].items():
            if tf in self._completed.get(symbol, {}):
                continue
            bars_collected = len(acc.bars)
            if bars_collected >= acc.target_bars:
                continue

            acc.bars.append(bar)
            if bars_collected == 0:
                acc.open_price = bar["open"]
            acc.high = max(acc.high, bar["high"])
            acc.low = min(acc.low, bar["low"])
            acc.close_price = bar["close"]
            acc.total_volume += vol
            acc.cum_pv += typical * vol
            acc.cum_vol += vol

            if len(acc.bars) >= acc.target_bars:
                self._finalize_range(symbol, tf, acc)

    def _finalize_range(self, symbol: str, tf: str, acc: _BarAccumulator) -> None:
        range_size = acc.high - acc.low
        body_size = abs(acc.close_price - acc.open_price)
        body_ratio = body_size / range_size if range_size > 1e-9 else 0.0

        avg_vol = self.avg_volumes.get(symbol, 1.0) or 1.0
        volume_ratio = acc.total_volume / (avg_vol * acc.target_bars) if avg_vol > 0 else 0.0

        atr = self.daily_atr.get(symbol, range_size) or range_size
        atr_ratio = range_size / atr if atr > 1e-9 else 0.0

        vwap = acc.cum_pv / acc.cum_vol if acc.cum_vol > 0 else acc.close_price

        quality = self._score_quality(
            body_ratio, volume_ratio, atr_ratio, acc, symbol
        )

        if acc.close_price > acc.open_price:
            bias = "BULLISH"
        elif acc.close_price < acc.open_price:
            bias = "BEARISH"
        else:
            bias = "NEUTRAL"

        rng = OpeningRange(
            timeframe=tf,
            high=acc.high,
            low=acc.low,
            open_price=acc.open_price,
            close_price=acc.close_price,
            range_size=range_size,
            body_size=body_size,
            body_ratio=body_ratio,
            volume=acc.total_volume,
            volume_ratio=volume_ratio,
            atr_ratio=atr_ratio,
            quality_score=quality,
            direction_bias=bias,
            vwap=vwap,
            established_at=datetime.utcnow(),
        )
        self._completed.setdefault(symbol, {})[tf] = rng
        logger.info(
            "Range established %s %s: H=%.2f L=%.2f quality=%.2f bias=%s",
            symbol, tf, rng.high, rng.low, quality, bias,
        )

    def _score_quality(
        self,
        body_ratio: float,
        volume_ratio: float,
        atr_ratio: float,
        acc: _BarAccumulator,
        symbol: str,
    ) -> float:
        body_score = np.clip(body_ratio / 0.6, 0.0, 1.0)

        vol_score = np.clip((volume_ratio - 0.5) / 1.0, 0.0, 1.0)

        if atr_ratio < 0.2:
            atr_score = atr_ratio / 0.2 * 0.3
        elif atr_ratio > 1.0:
            atr_score = max(0.0, 1.0 - (atr_ratio - 1.0))
        elif 0.3 <= atr_ratio <= 0.7:
            atr_score = 1.0
        else:
            atr_score = 0.7

        upper_wick = acc.high - max(acc.open_price, acc.close_price)
        lower_wick = min(acc.open_price, acc.close_price) - acc.low
        range_size = acc.high - acc.low if acc.high > acc.low else 1e-9
        wick_asym = abs(upper_wick - lower_wick) / range_size
        wick_score = np.clip(wick_asym / 0.5, 0.0, 1.0)

        containment_score = 0.5
        ovr = self.overnight_ranges.get(symbol)
        if ovr and ovr.get("high") and ovr.get("low"):
            ovr_h, ovr_l = ovr["high"], ovr["low"]
            if acc.high <= ovr_h and acc.low >= ovr_l:
                containment_score = 1.0
            else:
                containment_score = 0.2

        quality = (
            0.20 * body_score
            + 0.25 * vol_score
            + 0.25 * atr_score
            + 0.15 * wick_score
            + 0.15 * containment_score
        )
        return float(np.clip(quality, 0.0, 1.0))

    def is_complete(self, symbol: str, timeframe: Optional[str] = None) -> bool:
        tf = timeframe or self.primary_tf
        return tf in self._completed.get(symbol, {})

    def get_range(self, symbol: str, timeframe: Optional[str] = None) -> Optional[OpeningRange]:
        tf = timeframe or self.primary_tf
        return self._completed.get(symbol, {}).get(tf)

    def get_all_ranges(self, symbol: str) -> Dict[str, OpeningRange]:
        return dict(self._completed.get(symbol, {}))

    def get_session_vwap(self, symbol: str) -> float:
        cum_vol = self._session_cum_vol.get(symbol, 0)
        if cum_vol <= 0:
            return 0.0
        return self._session_cum_pv.get(symbol, 0) / cum_vol

    def get_bar_count(self, symbol: str) -> int:
        return len(self._session_bars.get(symbol, []))

    def get_recent_bars(self, symbol: str, n: int = 20) -> List[dict]:
        bars = self._session_bars.get(symbol, [])
        return bars[-n:] if len(bars) >= n else list(bars)
