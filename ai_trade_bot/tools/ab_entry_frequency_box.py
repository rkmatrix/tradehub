"""
Box-strategy entry-frequency A/B harness
========================================

Purpose
-------
Verify that the "enters too often" fixes applied to
``ai/strategies/box_trading_strategy.py`` actually reduce entry frequency
without killing legitimate signals. This is a focused, deterministic test
of the bug-fix surface area — NOT a P&L backtest.

Why a synthetic feed instead of historical data?
------------------------------------------------
* No real 5-minute intraday data is committed to the repo
  (``data/runtime_bars/`` is empty; CSVs in ``data/`` are daily).
* The bundled ``tools/backtest_box_trading.py`` downloads via ``yfinance``
  and prompts ``input()`` — unsuitable for automated A/B.
* The bug we want to verify is structural (signal regenerated every 30s
  poll while price dwells in a zone). A controlled synthetic feed that
  intentionally creates that dwell pattern is the cleanest probe; using
  noisy real data would only obscure whether the fix worked.

What we measure
---------------
For each configuration we count, across one trading day:

* ``signals_generated``  — non-None TradeSignal returned by the strategy
* ``signals_above_threshold`` — would have triggered an entry attempt
  in the runner (confidence >= ``min_signal_confidence``)
* ``confidence_hist`` — distribution of emitted confidence levels
* ``touches_top`` / ``touches_bottom`` — touch counts recorded
* ``zone_dwell_polls`` — total polls where price was inside a zone

Two configurations
------------------
* **BEFORE** — pre-fix behavior reconstructed via monkey-patch:
  * ``min_seconds_between_signals`` gate disabled
  * ``record_boundary_touch`` fires on every in-zone poll (no transition
    check) — the original bug
* **AFTER**  — current code with no patches

Both runs use a freshly constructed strategy instance over the SAME bar
data and the SAME poll cadence, so any delta is purely the fix surface.
"""
from __future__ import annotations

import sys
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, time as dtime
from pathlib import Path
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

# Make repo importable when run as `python tools/ab_entry_frequency_box.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.strategies.box_trading_strategy import BoxTradingStrategy  # noqa: E402

ET = ZoneInfo("America/New_York")


# ---------------------------------------------------------------------------
# Stub data provider — the strategy calls .get_historical_data(...) to get
# the previous day's daily bar so it can compute prev_day_high/low. We feed
# it exactly two daily bars: the previous session and a dummy current one.
# ---------------------------------------------------------------------------
class _StubDataProvider:
    def __init__(self, prev_day_high: float, prev_day_low: float, prev_day_close: float):
        self.prev_day_high = prev_day_high
        self.prev_day_low = prev_day_low
        self.prev_day_close = prev_day_close

    def get_historical_data(self, symbol: str, start: str, end: str, interval: str):
        if interval != "1d":
            return []
        return [
            {  # day -2: filler so index [-2] resolves cleanly
                "high": self.prev_day_high,
                "low": self.prev_day_low,
                "close": self.prev_day_close,
                "volume": 50_000_000,
            },
            {  # day -1: the "previous day" used by calculate_box_levels
                "high": self.prev_day_high,
                "low": self.prev_day_low,
                "close": self.prev_day_close,
                "volume": 50_000_000,
            },
        ]


# ---------------------------------------------------------------------------
# Synthetic 5-minute bar generator. We construct one session that deliberately
# dwells near the previous-day low for long stretches — the exact scenario
# where the original bug inflated boundary-touch counts.
# ---------------------------------------------------------------------------
@dataclass
class SyntheticBar:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


def build_session_bars(
    session_date: datetime,
    prev_low: float,
    prev_high: float,
    seed: int = 7,
) -> List[SyntheticBar]:
    """
    Build 78 five-minute bars (09:30 .. 16:00 ET) where price:

      * opens mid-range
      * walks down to the bottom zone around 10:30
      * dwells in/near the bottom zone for ~90 minutes (the bug scenario)
      * exits the zone, drifts up
      * re-enters the bottom zone briefly in the afternoon
      * closes mid-range

    Volume is elevated on each "touch" so volume confirmations can pass.
    """
    rng = random.Random(seed)
    bars: List[SyntheticBar] = []

    range_size = prev_high - prev_low
    mid = (prev_high + prev_low) / 2.0
    # The strategy defines the bottom zone in RANGE-POSITION units:
    #   position_in_range(price) = (price - prev_low) / (prev_high - prev_low)
    # and "bottom zone" = position <= bottom_threshold (0.007 for medium vol).
    # So the actual price band is [prev_low, prev_low + 0.007 * range].
    bottom_threshold = 0.007
    bottom_zone_top = prev_low + bottom_threshold * range_size  # e.g. 100.014 for 100..102
    # We place dwell prices comfortably inside that band but not pegged to the
    # boundary, so generated bar wicks don't flip in/out of the zone every tick.
    dwell_price = prev_low + 0.5 * bottom_threshold * range_size  # midpoint of zone

    # Deterministic shape: list of (target_price, jitter, volume_mult) per bar.
    # 78 bars total.
    shape: List[tuple] = []
    # 09:30 - 10:25 (12 bars): drift down from mid to just-above-zone
    for i in range(12):
        frac = i / 11
        target = mid - frac * (mid - bottom_zone_top * 1.0005)
        shape.append((target, 0.0005, 1.0))
    # 10:30 - 12:00 (18 bars): SUSTAINED DWELL inside bottom zone. This is the
    # exact pattern that triggered touch-count inflation in the pre-fix code.
    for _ in range(18):
        shape.append((dwell_price, 0.00015, 1.6))  # tiny jitter to stay in-zone
    # 12:05 - 13:30 (18 bars): drift back up toward midpoint (mean-reversion)
    for i in range(18):
        frac = i / 17
        target = bottom_zone_top + frac * (mid - bottom_zone_top)
        shape.append((target, 0.0008, 0.9))
    # 13:35 - 14:30 (12 bars): hover near mid
    for _ in range(12):
        shape.append((mid, 0.0010, 0.8))
    # 14:35 - 15:30 (12 bars): second visit to bottom zone (shorter dwell)
    for i in range(12):
        frac = i / 11
        target = mid - frac * (mid - dwell_price)
        shape.append((target, 0.0008, 1.3))
    # 15:35 - 16:00 (6 bars): rebound to mid
    for i in range(6):
        frac = i / 5
        target = dwell_price + frac * (mid - dwell_price)
        shape.append((target, 0.0008, 1.0))

    assert len(shape) == 78, f"expected 78 bars, built {len(shape)}"

    t = session_date.replace(hour=9, minute=30, second=0, microsecond=0)
    prev_close = mid
    for target, jitter, vol_mult in shape:
        # Gaussian-ish jitter via Random.uniform — deterministic by seed
        open_p = prev_close
        noise_close = target + rng.uniform(-1, 1) * jitter * target
        noise_high = max(open_p, noise_close) + abs(rng.uniform(0, 1)) * jitter * target
        noise_low = min(open_p, noise_close) - abs(rng.uniform(0, 1)) * jitter * target
        volume = int(rng.randint(80_000, 140_000) * vol_mult)
        bars.append(SyntheticBar(
            time=t, open=open_p, high=noise_high, low=noise_low,
            close=noise_close, volume=volume,
        ))
        prev_close = noise_close
        t = t + timedelta(minutes=5)

    return bars


def bars_to_dicts(bars: List[SyntheticBar]) -> List[Dict[str, Any]]:
    return [
        {"time": b.time, "open": b.open, "high": b.high, "low": b.low,
         "close": b.close, "volume": b.volume}
        for b in bars
    ]


# ---------------------------------------------------------------------------
# Replay engine — simulates the runner's 30-second poll loop against our
# synthetic 5-minute bars. At each poll we present the strategy with the
# most-recent COMPLETED bar's close as ``current_price`` and the last 50
# bars as ``recent_bars`` — identical to what ``box_trading_runner.py``
# does in ``_check_and_execute_signals`` / ``_get_recent_bars``.
# ---------------------------------------------------------------------------
@dataclass
class RunStats:
    label: str
    signals_generated: int = 0
    signals_above_threshold: int = 0
    confidence_hist: Dict[str, int] = field(default_factory=dict)
    touches_bottom: int = 0
    touches_top: int = 0
    zone_dwell_polls: int = 0  # polls where the latest close was in a zone
    distinct_entry_signals: int = 0  # signals counted only after a gap
    _last_entry_t: datetime = None  # internal


def _bucket(conf: float) -> str:
    if conf < 0.75:
        return "<0.75"
    if conf < 0.80:
        return "0.75-0.80"
    if conf < 0.90:
        return "0.80-0.90"
    if conf < 0.95:
        return "0.90-0.95"
    return ">=0.95"


def replay(
    strategy: BoxTradingStrategy,
    bars: List[SyntheticBar],
    session_date: datetime,
    min_signal_confidence: float,
    poll_seconds: int,
    label: str,
) -> RunStats:
    """
    Replay one session at ``poll_seconds`` cadence. Returns RunStats.
    The strategy mutates internal state in place, so callers should pass
    a fresh BoxTradingStrategy per run.
    """
    stats = RunStats(label=label)
    bar_dicts = bars_to_dicts(bars)

    # Walk wall-clock time at poll_seconds. At each tick, find the most
    # recently CLOSED 5-min bar and use it like the runner does.
    start = session_date.replace(hour=9, minute=30, second=0, microsecond=0)
    end = session_date.replace(hour=16, minute=0, second=0, microsecond=0)
    cur = start
    while cur <= end:
        # Index of most recently closed bar at time `cur`.
        # Bar i opens at bars[i].time and closes at bars[i].time + 5min.
        # We need bars whose close_time <= cur.
        idx = -1
        for i in range(len(bars) - 1, -1, -1):
            if bars[i].time + timedelta(minutes=5) <= cur:
                idx = i
                break
        if idx < 19:  # strategy needs >= 20 bars for confirmations
            cur += timedelta(seconds=poll_seconds)
            continue

        recent = bar_dicts[max(0, idx - 49): idx + 1]
        current_price = recent[-1]["close"]

        # Snapshot pre-call touch counts so we can attribute deltas to this poll
        pre_top = len(strategy.boundary_touch_history.get("SPY", {}).get("top", ()))
        pre_bot = len(strategy.boundary_touch_history.get("SPY", {}).get("bottom", ()))

        sig = strategy.generate_signal(
            symbol="SPY",
            current_price=current_price,
            current_time=cur,
            recent_bars=recent,
        )

        post_top = len(strategy.boundary_touch_history.get("SPY", {}).get("top", ()))
        post_bot = len(strategy.boundary_touch_history.get("SPY", {}).get("bottom", ()))
        stats.touches_top += max(0, post_top - pre_top)
        stats.touches_bottom += max(0, post_bot - pre_bot)

        # Track in-zone polls for context (independent of suppression gate).
        # Re-derive zone status from the same logic the strategy uses.
        box = strategy.box_cache.get(f"SPY_{cur.date()}")
        if box is not None:
            position = box.get_position_in_range(current_price)
            if position >= 1.0 - 0.007 or position <= 0.007:
                stats.zone_dwell_polls += 1

        if sig is not None:
            stats.signals_generated += 1
            stats.confidence_hist[_bucket(sig.confidence)] = (
                stats.confidence_hist.get(_bucket(sig.confidence), 0) + 1
            )
            if sig.confidence >= min_signal_confidence:
                stats.signals_above_threshold += 1
                # "Distinct entry signal" = separated by >= 60 seconds from prev.
                # In the buggy version every poll counted as a distinct entry.
                if (stats._last_entry_t is None
                        or (cur - stats._last_entry_t).total_seconds() >= 60):
                    stats.distinct_entry_signals += 1
                stats._last_entry_t = cur

        cur += timedelta(seconds=poll_seconds)

    return stats


# ---------------------------------------------------------------------------
# Monkey-patches to reconstruct the PRE-FIX (buggy) behavior on the same
# code. We deliberately do NOT edit the production module — we only patch
# the local strategy instance attributes / bound methods for the BEFORE run.
# ---------------------------------------------------------------------------
def make_strategy(config: Dict[str, Any], stub_dp: _StubDataProvider) -> BoxTradingStrategy:
    return BoxTradingStrategy(config, stub_dp)


def install_prefix_bug_behavior(strategy: BoxTradingStrategy) -> None:
    """
    Restore the two regressions that caused 'enters too often':

      1. Disable the min_seconds_between_signals gate.
      2. Make record_boundary_touch fire on every in-zone poll, ignoring
         the new outside->inside transition logic.

    Implementation:
      * (1) is bypassed by setting min_seconds_between_signals to 0 in
        the strategy's config.
      * (2) requires intercepting the post-zone-classification logic.
        The cleanest faithful reconstruction is to clear ``_zone_state``
        before each call so EVERY in-zone poll registers as a transition.
        That precisely reproduces the original "touch on every poll" bug.
    """
    strategy.config["min_seconds_between_signals"] = 0

    real_generate = strategy.generate_signal

    def _patched_generate_signal(*args, **kwargs):
        # Force the transition test to always succeed by wiping the zone
        # memory before each call. Equivalent to the pre-fix code path
        # that unconditionally called record_boundary_touch each poll.
        strategy._zone_state.clear()
        return real_generate(*args, **kwargs)

    strategy.generate_signal = _patched_generate_signal  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Main A/B
# ---------------------------------------------------------------------------
def _print_report(before: RunStats, after: RunStats) -> None:
    def pct_drop(b: int, a: int) -> str:
        if b == 0:
            return "n/a"
        return f"{(b - a) / b * 100:5.1f}% drop"

    print()
    print("=" * 78)
    print("BOX STRATEGY — ENTRY FREQUENCY A/B")
    print("=" * 78)
    rows = [
        ("Signals generated",
         before.signals_generated, after.signals_generated),
        ("Signals >= min_confidence (entry attempts)",
         before.signals_above_threshold, after.signals_above_threshold),
        ("Distinct entries (>=60s apart)",
         before.distinct_entry_signals, after.distinct_entry_signals),
        ("Boundary touches recorded (bottom)",
         before.touches_bottom, after.touches_bottom),
        ("Boundary touches recorded (top)",
         before.touches_top, after.touches_top),
        ("Polls while in a zone",
         before.zone_dwell_polls, after.zone_dwell_polls),
    ]
    print(f"{'Metric':45s}  {'BEFORE':>8s}  {'AFTER':>8s}   {'Delta':>14s}")
    print("-" * 78)
    for name, b, a in rows:
        print(f"{name:45s}  {b:>8d}  {a:>8d}   {pct_drop(b, a):>14s}")

    print()
    print("Confidence histogram:")
    print(f"  {'bucket':12s}  {'BEFORE':>8s}  {'AFTER':>8s}")
    buckets = sorted(set(before.confidence_hist) | set(after.confidence_hist))
    for b in buckets:
        bb = before.confidence_hist.get(b, 0)
        aa = after.confidence_hist.get(b, 0)
        print(f"  {b:12s}  {bb:>8d}  {aa:>8d}")
    print()
    print("Interpretation:")
    print("  - 'Polls while in a zone' should be roughly equal BEFORE / AFTER")
    print("    (same synthetic price path). Differences in everything else are")
    print("    attributable to the fixes.")
    print("  - 'Boundary touches' should fall sharply (touches now recorded only")
    print("    on outside->inside transitions, not on every 30s poll).")
    print("  - 'Distinct entries' should fall sharply (5-minute signal-suppression")
    print("    gate applies). Sustained dwell in the zone should yield AT MOST")
    print("    one entry per 5-minute window, not one per 30s poll.")
    print("=" * 78)
    print()


def main() -> int:
    # Construct one session. Choose round numbers so the bottom zone is
    # easy to reason about: prev_low = 100.00, prev_high = 102.00 (2% range).
    session_date = datetime(2026, 5, 11, tzinfo=ET)  # arbitrary Monday
    prev_low, prev_high = 100.00, 102.00
    prev_close = 101.00
    bars = build_session_bars(session_date, prev_low, prev_high, seed=7)

    stub_dp = _StubDataProvider(prev_high, prev_low, prev_close)

    # Use the same config keys the real bot uses, with the new gating values
    # the runner now reads. Keep the realistic 0.75 entry threshold for the
    # A/B so we can see the effect of touch-count inflation on entry rate.
    config = {
        "zone_calculation_mode": "adaptive",
        "adaptive_zones": {
            "low_volatility":    {"top_threshold": 0.003, "bottom_threshold": 0.003},
            "medium_volatility": {"top_threshold": 0.007, "bottom_threshold": 0.007},
            "high_volatility":   {"top_threshold": 0.012, "bottom_threshold": 0.012},
        },
        "middle_zone_avoid": 0.40,
        "gap_threshold": 0.02,
        "min_bars_for_alt_box": 10,
        "stop_loss_buffer": 0.003,
        "volatility_filter": {"min_atr_percent": 0.005},
        "breakout_detection": {
            "enabled": True, "volume_spike_threshold": 2.0,
            "momentum_threshold": 0.8, "consecutive_breaks": 2,
            "blacklist_duration_minutes": 120,
        },
        "whipsaw_protection": {
            "enabled": True, "max_stops_per_symbol_per_hour": 2,
            "blacklist_after_stops": 2, "blacklist_duration_minutes": 240,
            "cooldown_after_stop_minutes": 60,
        },
        "confirmations": {
            "use_rsi": True, "rsi_period": 14,
            "rsi_oversold": 30, "rsi_overbought": 70,
            "use_volume": True, "volume_threshold": 1.5,
            "require_rejection_candle": False,  # synthetic bars have no real wick pattern
            "check_momentum": True, "momentum_period": 10,
            "max_momentum_for_entry": 0.5,
        },
        # New keys added by the fix:
        "min_risk_reward": 1.2,            # keep loose so RR doesn't dominate
        "min_seconds_between_signals": 300,  # 5 minutes (the fix)
    }

    min_signal_confidence = 0.75
    poll_seconds = 30

    # ----- BEFORE -----
    s_before = make_strategy(dict(config), stub_dp)
    install_prefix_bug_behavior(s_before)
    before = replay(
        s_before, bars, session_date,
        min_signal_confidence=min_signal_confidence,
        poll_seconds=poll_seconds,
        label="BEFORE (pre-fix behavior)",
    )

    # ----- AFTER -----
    s_after = make_strategy(dict(config), stub_dp)
    after = replay(
        s_after, bars, session_date,
        min_signal_confidence=min_signal_confidence,
        poll_seconds=poll_seconds,
        label="AFTER (current code)",
    )

    _print_report(before, after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
