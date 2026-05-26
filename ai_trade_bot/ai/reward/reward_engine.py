"""
RewardEngine — per-trade risk-aware reward for the Phase 26 realtime loop.

Replaces the inline stub in runner/phase26_realtime_live.py (which always
returned 0.0). The reward is derived from realized trade PnL net of
commission, normalized by account equity, then penalized for running
drawdown and for gross exposure beyond a soft cap.

It is called inline in the trade-execution path, so it is designed to
never raise: any failure degrades to a 0.0 reward rather than interrupt
the trading loop. Configuration is loaded from configs/phase90_reward.yaml
when present; otherwise documented defaults are used.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

logger = logging.getLogger(__name__)


@dataclass
class RewardConfig:
    scale: float = 1.0
    normalize_by_equity: bool = True
    drawdown_penalty: float = 0.20
    exposure_penalty: float = 0.10
    exposure_soft_cap: float = 1.0
    loss_aversion: float = 1.0
    clip: float = 5.0


def _load_config(config_path: str | None) -> RewardConfig:
    cfg = RewardConfig()
    if not config_path:
        return cfg
    p = Path(config_path)
    if not p.is_file():
        logger.warning(
            "RewardEngine: config %s not found; using defaults.", config_path
        )
        return cfg
    try:
        import yaml  # pyyaml is already a project dependency

        with p.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        for field in cfg.__dataclass_fields__:
            if field in data and data[field] is not None:
                cur = getattr(cfg, field)
                setattr(cfg, field, type(cur)(data[field]))
        logger.info("RewardEngine: loaded config from %s", config_path)
    except Exception as e:
        logger.warning(
            "RewardEngine: failed to read %s (%s); using defaults.",
            config_path,
            e,
        )
    return cfg


class RewardEngine:
    """Risk-aware per-trade reward.

    Usage (matches runner/phase26_realtime_live.py):

        engine = RewardEngine(config_path="configs/phase90_reward.yaml")
        r = engine.compute_reward({"info": trade_info})

    ``trade_info`` is the dict built by the realtime loop and carries:
    symbol, side, qty, price, pnl, commission, equity_before,
    equity_after, gross_exposure.
    """

    def __init__(self, config_path: str | None = None, **kwargs: Any) -> None:
        # Accept and ignore extra kwargs so future call-site additions
        # (e.g. a positional/keyword change) cannot break construction.
        self.cfg = _load_config(config_path)
        self._peak_equity: float | None = None

    def reset(self, equity0: float | None = None) -> None:
        """Reset the running drawdown tracker (e.g. at session start)."""
        self._peak_equity = float(equity0) if equity0 else None

    def compute_reward(self, payload: Mapping[str, Any] | None) -> float:
        try:
            return self._compute(payload or {})
        except Exception as e:  # never break the trading loop
            logger.warning(
                "RewardEngine.compute_reward failed (%s); returning 0.0", e
            )
            return 0.0

    # ------------------------------------------------------------------ #
    def _compute(self, payload: Mapping[str, Any]) -> float:
        info: Any = payload.get("info", payload) if isinstance(payload, Mapping) else {}
        if not isinstance(info, Mapping):
            info = {}

        pnl = float(info.get("pnl", 0.0) or 0.0)
        commission = float(info.get("commission", 0.0) or 0.0)
        equity_before = float(info.get("equity_before", 0.0) or 0.0)
        equity_after = float(
            info.get("equity_after", equity_before) or equity_before
        )
        gross_exposure = float(info.get("gross_exposure", 0.0) or 0.0)

        net = pnl - commission
        if net < 0.0:
            net *= max(1.0, self.cfg.loss_aversion)

        base = equity_before if equity_before > 0.0 else equity_after
        if self.cfg.normalize_by_equity and base > 0.0:
            reward = net / base
        else:
            reward = net

        # Running drawdown penalty (tracked across calls on realized equity).
        if equity_after > 0.0:
            self._peak_equity = (
                max(self._peak_equity, equity_after)
                if self._peak_equity
                else equity_after
            )
            dd = max(0.0, (self._peak_equity - equity_after) / self._peak_equity)
            reward -= self.cfg.drawdown_penalty * dd

        # Gross-exposure penalty beyond the soft cap (quadratic, gentle).
        over = max(0.0, gross_exposure - self.cfg.exposure_soft_cap)
        if over > 0.0:
            reward -= self.cfg.exposure_penalty * (over ** 2)

        reward *= self.cfg.scale
        if self.cfg.clip > 0.0:
            reward = max(-self.cfg.clip, min(self.cfg.clip, reward))
        return float(reward)
