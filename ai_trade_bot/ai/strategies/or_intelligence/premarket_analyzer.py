"""
Layer 1: Pre-Market Intelligence Engine
Gap analysis, overnight range, higher-timeframe trend detection,
macro regime assessment -- all run before 9:30 AM to build daily context.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class PreMarketContext:
    """Full pre-market intelligence snapshot for a single symbol."""
    symbol: str
    gap_pct: float = 0.0
    gap_type: str = "tiny"
    gap_fill_probability: float = 0.5
    overnight_range_high: float = 0.0
    overnight_range_low: float = 0.0
    overnight_range_atr_ratio: float = 0.0
    premarket_volume_ratio: float = 0.0
    price_in_overnight_range: float = 0.5
    daily_trend: str = "NEUTRAL"
    daily_trend_strength: float = 0.0
    htf_15m_trend: str = "NEUTRAL"
    htf_15m_trend_strength: float = 0.0
    macro_regime: str = "NEUTRAL"
    vix_level: float = 20.0
    daily_atr: float = 0.0
    avg_volume_1m: float = 0.0
    prev_day_close: float = 0.0
    tradeable: bool = True
    bias: str = "NEUTRAL"
    confidence_multiplier: float = 1.0
    reasons: List[str] = field(default_factory=list)


GAP_FILL_PROBS = {
    "tiny": 0.80,
    "small": 0.70,
    "medium": 0.50,
    "large": 0.35,
}


class PreMarketAnalyzer:
    """
    Runs once before market open to build the day's context for each symbol.
    """

    def __init__(self, config: dict, data_provider=None):
        self.config = config
        self.data_provider = data_provider
        self.symbols: List[str] = config.get("symbols", [])

    def analyze(self, symbol: str) -> PreMarketContext:
        ctx = PreMarketContext(symbol=symbol)

        try:
            daily_data = self._fetch_daily_bars(symbol, lookback_days=60)
        except Exception as e:
            logger.warning("Failed to fetch daily data for %s: %s", symbol, e)
            daily_data = None

        if daily_data is not None and len(daily_data) >= 5:
            ctx.prev_day_close = float(daily_data["close"].iloc[-1])
            ctx.daily_atr = self._compute_atr(daily_data, period=14)
            ctx.avg_volume_1m = float(daily_data["volume"].iloc[-20:].mean()) / 390.0
            self._analyze_gap(ctx, daily_data)
            self._analyze_daily_trend(ctx, daily_data)
        else:
            ctx.reasons.append("Insufficient daily data")

        try:
            bars_15m = self._fetch_15m_bars(symbol, lookback_bars=30)
            if bars_15m is not None and len(bars_15m) >= 10:
                self._analyze_15m_trend(ctx, bars_15m)
        except Exception as e:
            logger.warning("Failed to fetch 15m data for %s: %s", symbol, e)

        self._analyze_macro_regime(ctx)

        try:
            self._analyze_overnight_range(ctx, symbol)
        except Exception as e:
            logger.debug("No pre-market data for %s: %s", symbol, e)

        self._compute_bias_and_confidence(ctx)
        self._check_tradeable(ctx)

        logger.info(
            "PreMarket %s: bias=%s conf=%.2f trend_d=%s trend_15m=%s regime=%s gap=%.2f%% tradeable=%s",
            symbol, ctx.bias, ctx.confidence_multiplier, ctx.daily_trend,
            ctx.htf_15m_trend, ctx.macro_regime, ctx.gap_pct * 100, ctx.tradeable,
        )
        return ctx

    def analyze_all(self) -> Dict[str, PreMarketContext]:
        results = {}
        for sym in self.symbols:
            results[sym] = self.analyze(sym)
        return results

    def _fetch_daily_bars(self, symbol: str, lookback_days: int = 60) -> Optional[pd.DataFrame]:
        if self.data_provider is None:
            return self._fetch_via_yfinance(symbol, interval="1d", period=f"{lookback_days}d")

        try:
            end = datetime.now().strftime("%Y-%m-%d")
            start = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
            data = self.data_provider.get_historical_data(
                symbol=symbol, start=start, end=end, interval="1d"
            )
            if isinstance(data, list) and len(data) > 0:
                return pd.DataFrame(data)
            if isinstance(data, pd.DataFrame):
                return data
        except Exception:
            pass

        return self._fetch_via_yfinance(symbol, interval="1d", period=f"{lookback_days}d")

    def _fetch_15m_bars(self, symbol: str, lookback_bars: int = 30) -> Optional[pd.DataFrame]:
        return self._fetch_via_yfinance(symbol, interval="15m", period="5d")

    def _fetch_via_yfinance(
        self, symbol: str, interval: str = "1d", period: str = "60d"
    ) -> Optional[pd.DataFrame]:
        try:
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            df = ticker.history(period=period, interval=interval)
            if df is None or df.empty:
                return None
            df.columns = [c.lower() for c in df.columns]
            df = df.reset_index()
            return df
        except Exception as e:
            logger.warning("yfinance fetch failed for %s: %s", symbol, e)
            return None

    def _compute_atr(self, df: pd.DataFrame, period: int = 14) -> float:
        if len(df) < period + 1:
            if "high" in df.columns and "low" in df.columns:
                return float((df["high"] - df["low"]).mean())
            return 0.0

        high = df["high"].values
        low = df["low"].values
        close = df["close"].values

        tr_list = []
        for i in range(1, len(high)):
            tr = max(
                high[i] - low[i],
                abs(high[i] - close[i - 1]),
                abs(low[i] - close[i - 1]),
            )
            tr_list.append(tr)

        if len(tr_list) < period:
            return float(np.mean(tr_list)) if tr_list else 0.0

        atr = np.mean(tr_list[-period:])
        return float(atr)

    def _analyze_gap(self, ctx: PreMarketContext, daily_data: pd.DataFrame) -> None:
        if len(daily_data) < 2:
            return
        prev_close = float(daily_data["close"].iloc[-2])
        last_close = float(daily_data["close"].iloc[-1])

        if prev_close <= 0:
            return

        ctx.gap_pct = (last_close - prev_close) / prev_close
        ctx.prev_day_close = prev_close

        abs_gap = abs(ctx.gap_pct)
        if abs_gap < 0.003:
            ctx.gap_type = "tiny"
        elif abs_gap < 0.01:
            ctx.gap_type = "small"
        elif abs_gap < 0.02:
            ctx.gap_type = "medium"
        else:
            ctx.gap_type = "large"

        ctx.gap_fill_probability = GAP_FILL_PROBS.get(ctx.gap_type, 0.5)

    def _analyze_daily_trend(self, ctx: PreMarketContext, daily_data: pd.DataFrame) -> None:
        closes = daily_data["close"].values
        if len(closes) < 20:
            return

        ema20 = self._ema(closes, 20)
        last_price = closes[-1]
        ema_val = ema20[-1]

        ema_slope = (ema20[-1] - ema20[-5]) / max(abs(ema20[-5]), 1e-9) if len(ema20) >= 5 else 0.0

        above_ema = last_price > ema_val

        if above_ema and ema_slope > 0.005:
            ctx.daily_trend = "BULLISH"
            ctx.daily_trend_strength = min(1.0, abs(ema_slope) * 20)
        elif not above_ema and ema_slope < -0.005:
            ctx.daily_trend = "BEARISH"
            ctx.daily_trend_strength = min(1.0, abs(ema_slope) * 20)
        else:
            ctx.daily_trend = "NEUTRAL"
            ctx.daily_trend_strength = 0.0

    def _analyze_15m_trend(self, ctx: PreMarketContext, bars_15m: pd.DataFrame) -> None:
        highs = bars_15m["high"].values
        lows = bars_15m["low"].values

        if len(highs) < 10:
            return

        hh_count = 0
        ll_count = 0
        lh_count = 0
        hl_count = 0

        for i in range(2, min(len(highs), 20)):
            if highs[i] > highs[i - 2]:
                hh_count += 1
            else:
                lh_count += 1
            if lows[i] > lows[i - 2]:
                hl_count += 1
            else:
                ll_count += 1

        bullish_score = hh_count + hl_count
        bearish_score = lh_count + ll_count
        total = bullish_score + bearish_score

        if total == 0:
            return

        ratio = bullish_score / total

        if ratio > 0.65:
            ctx.htf_15m_trend = "BULLISH"
            ctx.htf_15m_trend_strength = min(1.0, (ratio - 0.5) * 4)
        elif ratio < 0.35:
            ctx.htf_15m_trend = "BEARISH"
            ctx.htf_15m_trend_strength = min(1.0, (0.5 - ratio) * 4)
        else:
            ctx.htf_15m_trend = "NEUTRAL"
            ctx.htf_15m_trend_strength = 0.0

    def _analyze_macro_regime(self, ctx: PreMarketContext) -> None:
        try:
            vix_data = self._fetch_via_yfinance("^VIX", interval="1d", period="5d")
            if vix_data is not None and len(vix_data) > 0:
                ctx.vix_level = float(vix_data["close"].iloc[-1])
        except Exception:
            ctx.vix_level = 20.0

        if ctx.vix_level < 18:
            ctx.macro_regime = "RISK_ON"
        elif ctx.vix_level > 25:
            ctx.macro_regime = "RISK_OFF"
        else:
            ctx.macro_regime = "NEUTRAL"

    def _analyze_overnight_range(self, ctx: PreMarketContext, symbol: str) -> None:
        try:
            df = self._fetch_via_yfinance(symbol, interval="1m", period="1d")
            if df is None or df.empty:
                return

            if "datetime" in df.columns:
                ts_col = "datetime"
            elif "date" in df.columns:
                ts_col = "date"
            else:
                return

            ctx.overnight_range_high = float(df["high"].max())
            ctx.overnight_range_low = float(df["low"].min())

            if ctx.daily_atr > 0:
                ovr_range = ctx.overnight_range_high - ctx.overnight_range_low
                ctx.overnight_range_atr_ratio = ovr_range / ctx.daily_atr

            last_price = float(df["close"].iloc[-1])
            ovr_size = ctx.overnight_range_high - ctx.overnight_range_low
            if ovr_size > 0:
                ctx.price_in_overnight_range = (last_price - ctx.overnight_range_low) / ovr_size
            else:
                ctx.price_in_overnight_range = 0.5
        except Exception:
            pass

    def _compute_bias_and_confidence(self, ctx: PreMarketContext) -> None:
        bias_score = 0.0

        if ctx.daily_trend == "BULLISH":
            bias_score += 0.3 * ctx.daily_trend_strength
        elif ctx.daily_trend == "BEARISH":
            bias_score -= 0.3 * ctx.daily_trend_strength

        if ctx.htf_15m_trend == "BULLISH":
            bias_score += 0.4 * ctx.htf_15m_trend_strength
        elif ctx.htf_15m_trend == "BEARISH":
            bias_score -= 0.4 * ctx.htf_15m_trend_strength

        if ctx.gap_pct > 0.003:
            bias_score += 0.1
        elif ctx.gap_pct < -0.003:
            bias_score -= 0.1

        if ctx.price_in_overnight_range > 0.7:
            bias_score += 0.1
        elif ctx.price_in_overnight_range < 0.3:
            bias_score -= 0.1

        if bias_score > 0.15:
            ctx.bias = "LONG"
        elif bias_score < -0.15:
            ctx.bias = "SHORT"
        else:
            ctx.bias = "NEUTRAL"

        conf = 1.0
        trend_aligned = (
            (ctx.daily_trend == ctx.htf_15m_trend and ctx.daily_trend != "NEUTRAL")
        )
        if trend_aligned:
            conf += 0.2

        if ctx.macro_regime == "RISK_OFF":
            conf -= 0.3
        elif ctx.macro_regime == "RISK_ON":
            conf += 0.1

        if ctx.gap_type == "large":
            conf -= 0.1

        if ctx.premarket_volume_ratio > 1.5:
            conf += 0.1
        elif ctx.premarket_volume_ratio < 0.5 and ctx.premarket_volume_ratio > 0:
            conf -= 0.1

        ctx.confidence_multiplier = float(np.clip(conf, 0.5, 1.5))

    def _check_tradeable(self, ctx: PreMarketContext) -> None:
        ctx.tradeable = True

        if ctx.macro_regime == "RISK_OFF" and ctx.vix_level > 35:
            ctx.tradeable = False
            ctx.reasons.append(f"VIX too high: {ctx.vix_level:.1f}")

        if ctx.daily_atr > 0 and ctx.gap_pct != 0:
            gap_dollar = abs(ctx.gap_pct * ctx.prev_day_close)
            if gap_dollar > 2.0 * ctx.daily_atr:
                ctx.tradeable = False
                ctx.reasons.append("Gap exceeds 2x ATR -- too volatile")

    @staticmethod
    def _ema(data: np.ndarray, period: int) -> np.ndarray:
        alpha = 2.0 / (period + 1)
        ema = np.empty_like(data, dtype=float)
        ema[0] = data[0]
        for i in range(1, len(data)):
            ema[i] = alpha * data[i] + (1 - alpha) * ema[i - 1]
        return ema
