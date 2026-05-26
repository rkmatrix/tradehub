"""
Layer 7: Self-Learning Adaptive Engine
Mistake journal, rolling performance tracking, dynamic parameter tuning,
setup grade classification, and Kelly criterion sizing -- all persistent.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict, deque
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

logger = logging.getLogger(__name__)


MISTAKE_TYPES = {
    "FAKE_BREAKOUT": {"param": "min_conviction", "adj": 0.03, "min": 0.30, "max": 0.80},
    "WRONG_DIRECTION": {"param": "trend_agent_weight", "adj": 0.03, "min": 0.10, "max": 0.50},
    "NO_VOLUME": {"param": "min_volume_surge", "adj": 0.1, "min": 0.8, "max": 2.5},
    "BAD_TIMING": {"param": "session_window_minutes", "adj": -5, "min": 30, "max": 120},
    "OVERSIZE": {"param": "max_risk_per_trade_pct", "adj": -0.002, "min": 0.005, "max": 0.02},
    "HELD_TOO_LONG": {"param": "time_decay_exit_bars", "adj": -3, "min": 20, "max": 60},
    "CORRELATION_MISS": {"param": "require_correlation", "adj": 1, "min": 0, "max": 1},
}


@dataclass
class TradeRecord:
    """Immutable record of a completed trade."""
    symbol: str
    direction: str
    entry_price: float
    exit_price: float
    pnl: float
    r_multiple: float
    setup_grade: str
    entry_time: str
    exit_time: str
    exit_reason: str
    conviction: float
    fake_prob: float
    htf_trend: str
    macro_regime: str
    volume_surge: float
    correlation_confirmed: bool
    agents_agreed: int
    agents_total: int
    hold_bars: int
    date: str


@dataclass
class MistakeEntry:
    """A single mistake in the journal."""
    mistake_type: str
    symbol: str
    date: str
    trade_details: str
    auto_adjustment: str


class AdaptiveEngine:
    """
    Self-learning engine that improves the bot by analyzing every trade,
    categorizing mistakes, and auto-tuning parameters within safety bounds.
    All state persists to JSON files and survives restarts.
    """

    def __init__(self, config: dict):
        self.config = config
        self.enabled: bool = config.get("self_learning_enabled", True)
        self.min_trades_for_tuning: int = config.get("self_learning_min_trades", 20)
        self.tune_every_n: int = config.get("tune_every_n_trades", 20)

        base_dir = Path(config.get("data_dir", "data/meta"))
        base_dir.mkdir(parents=True, exist_ok=True)

        self._perf_path = base_dir / "or_performance.json"
        self._mistakes_path = base_dir / "or_mistake_journal.json"
        self._params_path = base_dir / "or_parameters.json"
        self._weights_path = base_dir / "or_agent_weights.json"

        self._trade_history: List[TradeRecord] = []
        self._mistake_journal: List[MistakeEntry] = []
        self._perf_by_symbol: Dict[str, Dict] = defaultdict(
            lambda: {"wins": 0, "losses": 0, "pnl": 0.0, "trades": 0, "r_sum": 0.0}
        )
        self._perf_by_grade: Dict[str, Dict] = defaultdict(
            lambda: {"wins": 0, "losses": 0, "pnl": 0.0, "trades": 0, "r_sum": 0.0,
                      "avg_win": 0.0, "avg_loss": 0.0}
        )
        self._perf_by_hour: Dict[int, Dict] = defaultdict(
            lambda: {"wins": 0, "losses": 0, "trades": 0}
        )
        self._perf_by_regime: Dict[str, Dict] = defaultdict(
            lambda: {"wins": 0, "losses": 0, "trades": 0}
        )
        self._mistake_counts: Dict[str, int] = defaultdict(int)

        self._current_params: Dict[str, Any] = {}
        self._agent_weights: Dict[str, float] = {}

        self._load_state()

    def _load_state(self) -> None:
        self._current_params = self._load_json(self._params_path) or {}
        self._agent_weights = self._load_json(self._weights_path) or {}

        perf = self._load_json(self._perf_path) or {}
        if perf.get("trade_history"):
            for t in perf["trade_history"][-200:]:
                try:
                    self._trade_history.append(TradeRecord(**t))
                except Exception:
                    pass

        if perf.get("by_symbol"):
            for sym, data in perf["by_symbol"].items():
                self._perf_by_symbol[sym].update(data)
        if perf.get("by_grade"):
            for g, data in perf["by_grade"].items():
                self._perf_by_grade[g].update(data)
        if perf.get("by_hour"):
            for h, data in perf["by_hour"].items():
                self._perf_by_hour[int(h)].update(data)
        if perf.get("by_regime"):
            for r, data in perf["by_regime"].items():
                self._perf_by_regime[r].update(data)

        mistakes = self._load_json(self._mistakes_path) or {}
        if mistakes.get("entries"):
            for m in mistakes["entries"][-100:]:
                try:
                    self._mistake_journal.append(MistakeEntry(**m))
                except Exception:
                    pass
        if mistakes.get("counts"):
            self._mistake_counts.update(mistakes["counts"])

        logger.info(
            "Adaptive engine loaded: %d trades, %d mistakes, %d params, %d agent weights",
            len(self._trade_history), len(self._mistake_journal),
            len(self._current_params), len(self._agent_weights),
        )

    def _save_state(self) -> None:
        perf = {
            "trade_history": [
                {k: v for k, v in t.__dict__.items()} for t in self._trade_history[-200:]
            ],
            "by_symbol": dict(self._perf_by_symbol),
            "by_grade": dict(self._perf_by_grade),
            "by_hour": {str(k): v for k, v in self._perf_by_hour.items()},
            "by_regime": dict(self._perf_by_regime),
            "total_trades": len(self._trade_history),
            "last_updated": datetime.utcnow().isoformat(),
        }
        self._save_json(self._perf_path, perf)

        mistakes = {
            "entries": [
                {k: v for k, v in m.__dict__.items()} for m in self._mistake_journal[-100:]
            ],
            "counts": dict(self._mistake_counts),
            "last_updated": datetime.utcnow().isoformat(),
        }
        self._save_json(self._mistakes_path, mistakes)

        self._save_json(self._params_path, self._current_params)
        self._save_json(self._weights_path, self._agent_weights)

    def record_trade(self, trade: TradeRecord) -> Dict[str, Any]:
        self._trade_history.append(trade)

        is_win = trade.pnl > 0
        sym_perf = self._perf_by_symbol[trade.symbol]
        sym_perf["trades"] += 1
        sym_perf["pnl"] += trade.pnl
        sym_perf["r_sum"] += trade.r_multiple
        if is_win:
            sym_perf["wins"] += 1
        else:
            sym_perf["losses"] += 1

        grade_perf = self._perf_by_grade[trade.setup_grade]
        grade_perf["trades"] += 1
        grade_perf["pnl"] += trade.pnl
        grade_perf["r_sum"] += trade.r_multiple
        if is_win:
            grade_perf["wins"] += 1
            alpha = 0.2
            grade_perf["avg_win"] = (1 - alpha) * grade_perf.get("avg_win", trade.pnl) + alpha * trade.pnl
        else:
            grade_perf["losses"] += 1
            alpha = 0.2
            grade_perf["avg_loss"] = (1 - alpha) * grade_perf.get("avg_loss", abs(trade.pnl)) + alpha * abs(trade.pnl)

        try:
            hour = int(trade.entry_time.split("T")[1].split(":")[0]) if "T" in trade.entry_time else 10
        except Exception:
            hour = 10
        hour_perf = self._perf_by_hour[hour]
        hour_perf["trades"] += 1
        if is_win:
            hour_perf["wins"] += 1
        else:
            hour_perf["losses"] += 1

        regime_perf = self._perf_by_regime[trade.macro_regime]
        regime_perf["trades"] += 1
        if is_win:
            regime_perf["wins"] += 1
        else:
            regime_perf["losses"] += 1

        adjustments = {}
        if not is_win:
            adjustments = self._analyze_mistake(trade)

        total = len(self._trade_history)
        if total > 0 and total % self.tune_every_n == 0 and total >= self.min_trades_for_tuning:
            tune_result = self._auto_tune()
            adjustments.update(tune_result)

        self._save_state()
        return adjustments

    def _analyze_mistake(self, trade: TradeRecord) -> Dict[str, str]:
        adjustments = {}
        date = trade.date

        if trade.fake_prob > 0.4 and trade.r_multiple < -0.5:
            self._add_mistake("FAKE_BREAKOUT", trade.symbol, date,
                              f"Fake prob was {trade.fake_prob:.2f}, lost {trade.r_multiple:.1f}R")
            adjustments["FAKE_BREAKOUT"] = "Tightened conviction threshold"

        trend_aligned = (
            (trade.direction == "LONG" and trade.htf_trend == "BULLISH")
            or (trade.direction == "SHORT" and trade.htf_trend == "BEARISH")
        )
        if not trend_aligned and trade.htf_trend != "NEUTRAL":
            self._add_mistake("WRONG_DIRECTION", trade.symbol, date,
                              f"Traded {trade.direction} against {trade.htf_trend} trend")
            adjustments["WRONG_DIRECTION"] = "Increased trend agent weight"

        if trade.volume_surge < 1.0:
            self._add_mistake("NO_VOLUME", trade.symbol, date,
                              f"Volume surge was only {trade.volume_surge:.2f}x")
            adjustments["NO_VOLUME"] = "Raised volume threshold"

        if trade.hold_bars > 30 and trade.r_multiple < 0:
            self._add_mistake("HELD_TOO_LONG", trade.symbol, date,
                              f"Held {trade.hold_bars} bars, lost {trade.r_multiple:.1f}R")
            adjustments["HELD_TOO_LONG"] = "Tightened time decay"

        if not trade.correlation_confirmed and trade.r_multiple < -0.5:
            self._add_mistake("CORRELATION_MISS", trade.symbol, date,
                              f"No correlation confirmation, lost {trade.r_multiple:.1f}R")

        return adjustments

    def _add_mistake(self, mtype: str, symbol: str, date: str, details: str) -> None:
        self._mistake_counts[mtype] += 1

        spec = MISTAKE_TYPES.get(mtype, {})
        param = spec.get("param", "")
        adj = spec.get("adj", 0)
        pmin = spec.get("min", 0)
        pmax = spec.get("max", 1)

        auto_adj = ""
        recent_count = sum(
            1 for m in self._mistake_journal[-20:] if m.mistake_type == mtype
        )
        if recent_count >= 3 and param:
            current = self._current_params.get(param, None)
            if current is not None:
                new_val = current + adj
                new_val = max(pmin, min(pmax, new_val))
                if new_val != current:
                    self._current_params[param] = new_val
                    auto_adj = f"Auto-adjusted {param}: {current} -> {new_val}"
                    logger.info("Self-learning: %s", auto_adj)

        self._mistake_journal.append(MistakeEntry(
            mistake_type=mtype,
            symbol=symbol,
            date=date,
            trade_details=details,
            auto_adjustment=auto_adj,
        ))

    def _auto_tune(self) -> Dict[str, str]:
        result = {}
        recent = self._trade_history[-self.tune_every_n:]
        if not recent:
            return result

        wins = sum(1 for t in recent if t.pnl > 0)
        total = len(recent)
        win_rate = wins / total if total > 0 else 0.5

        current_conviction = self._current_params.get("min_conviction", 0.45)
        if win_rate < 0.45 and current_conviction < 0.75:
            new_val = min(0.75, current_conviction + 0.03)
            self._current_params["min_conviction"] = new_val
            result["min_conviction"] = f"{current_conviction:.2f} -> {new_val:.2f} (win rate {win_rate:.1%})"
        elif win_rate > 0.65 and current_conviction > 0.35:
            new_val = max(0.35, current_conviction - 0.02)
            self._current_params["min_conviction"] = new_val
            result["min_conviction"] = f"{current_conviction:.2f} -> {new_val:.2f} (win rate {win_rate:.1%})"

        current_fake = self._current_params.get("max_fake_prob", 0.60)
        fake_losses = sum(1 for t in recent if t.fake_prob > 0.4 and t.pnl < 0)
        if fake_losses >= 3 and current_fake > 0.35:
            new_val = max(0.35, current_fake - 0.05)
            self._current_params["max_fake_prob"] = new_val
            result["max_fake_prob"] = f"{current_fake:.2f} -> {new_val:.2f}"

        return result

    def get_symbol_win_rate(self, symbol: str) -> float:
        perf = self._perf_by_symbol.get(symbol, {})
        total = perf.get("trades", 0)
        if total < 5:
            return 0.5
        return perf.get("wins", 0) / total

    def get_grade_stats(self, grade: str) -> Dict[str, float]:
        perf = self._perf_by_grade.get(grade, {})
        total = perf.get("trades", 0)
        if total < 5:
            return {"win_rate": 0.5, "avg_r": 0.0, "trades": total}
        return {
            "win_rate": perf.get("wins", 0) / total,
            "avg_r": perf.get("r_sum", 0) / total,
            "avg_win": perf.get("avg_win", 0),
            "avg_loss": perf.get("avg_loss", 0),
            "trades": total,
        }

    def should_skip_symbol(self, symbol: str) -> bool:
        perf = self._perf_by_symbol.get(symbol, {})
        if perf.get("trades", 0) < 10:
            return False
        win_rate = perf.get("wins", 0) / perf["trades"]
        return win_rate < 0.40

    def get_current_params(self) -> Dict[str, Any]:
        return dict(self._current_params)

    def get_agent_weights(self) -> Dict[str, float]:
        return dict(self._agent_weights)

    def get_kelly_size(self, grade: str, equity: float, risk_per_share: float) -> float:
        stats = self.get_grade_stats(grade)
        if stats["trades"] < self.min_trades_for_tuning:
            return 0.0

        win_rate = stats["win_rate"]
        avg_win = stats.get("avg_win", 1.0)
        avg_loss = stats.get("avg_loss", 1.0) or 1.0

        b = avg_win / avg_loss
        kelly = (win_rate * b - (1 - win_rate)) / b if b > 0 else 0
        kelly = max(0.0, min(0.5, kelly))

        fractional = kelly * 0.25
        fractional = max(0.10, min(0.50, fractional))

        dollar_risk = equity * fractional
        shares = dollar_risk / risk_per_share if risk_per_share > 0 else 0
        return max(0, round(shares))

    def get_rolling_stats(self, n: int = 20) -> Dict[str, Any]:
        recent = self._trade_history[-n:]
        if not recent:
            return {"trades": 0, "win_rate": 0, "avg_r": 0, "profit_factor": 0, "pnl": 0}

        wins = [t for t in recent if t.pnl > 0]
        losses = [t for t in recent if t.pnl <= 0]

        total_win = sum(t.pnl for t in wins) if wins else 0
        total_loss = abs(sum(t.pnl for t in losses)) if losses else 0

        return {
            "trades": len(recent),
            "win_rate": len(wins) / len(recent) if recent else 0,
            "avg_r": np.mean([t.r_multiple for t in recent]) if recent else 0,
            "avg_winner_r": np.mean([t.r_multiple for t in wins]) if wins else 0,
            "avg_loser_r": np.mean([t.r_multiple for t in losses]) if losses else 0,
            "profit_factor": total_win / total_loss if total_loss > 0 else float("inf"),
            "pnl": sum(t.pnl for t in recent),
            "best_trade": max((t.pnl for t in recent), default=0),
            "worst_trade": min((t.pnl for t in recent), default=0),
        }

    def get_daily_learning_summary(self) -> Dict[str, Any]:
        today = datetime.utcnow().strftime("%Y-%m-%d")
        today_trades = [t for t in self._trade_history if t.date == today]
        today_mistakes = [m for m in self._mistake_journal if m.date == today]

        return {
            "trades_today": len(today_trades),
            "wins_today": sum(1 for t in today_trades if t.pnl > 0),
            "losses_today": sum(1 for t in today_trades if t.pnl <= 0),
            "pnl_today": sum(t.pnl for t in today_trades),
            "mistakes_today": [m.mistake_type for m in today_mistakes],
            "adjustments_today": [m.auto_adjustment for m in today_mistakes if m.auto_adjustment],
            "rolling_stats": self.get_rolling_stats(20),
            "current_params": self.get_current_params(),
            "symbols_to_skip": [
                s for s in self._perf_by_symbol
                if self.should_skip_symbol(s)
            ],
        }

    def initialize_params(self, base_config: dict) -> None:
        defaults = {
            "min_conviction": base_config.get("min_conviction", 0.45),
            "max_fake_prob": base_config.get("max_fake_prob", 0.60),
            "retest_proximity_pct": base_config.get("retest_proximity_pct", 0.002),
            "min_volume_surge": 1.0,
            "max_risk_per_trade_pct": base_config.get("max_risk_per_trade_pct", 0.01),
            "time_decay_exit_bars": base_config.get("time_decay_exit_bars", 45),
            "session_window_minutes": base_config.get("no_entry_after_minutes", 90),
            "trend_agent_weight": 0.25,
            "require_correlation": 0,
        }
        for k, v in defaults.items():
            if k not in self._current_params:
                self._current_params[k] = v
        self._save_state()

    @staticmethod
    def _load_json(path: Path) -> Optional[dict]:
        try:
            if path.exists():
                with open(path, "r") as f:
                    return json.load(f)
        except Exception as e:
            logger.warning("Failed to load %s: %s", path, e)
        return None

    @staticmethod
    def _save_json(path: Path, data: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w") as f:
                json.dump(data, f, indent=2, default=str)
        except Exception as e:
            logger.error("Failed to save %s: %s", path, e)
