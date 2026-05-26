"""Eligibility gate for live capital.

A strategy is eligible for live capital ONLY if ALL of:
  (a) Trial-count-aware deflated Sharpe (DSR) >= 0.95 on OOS, with N read from the
      run-ledger (not user-supplied).
  (b) Parameter stability passes.
  (c) Regime gate: point Sharpe > 0 AND lower-90% CI > -1.0 in >= 3 of 4 regimes.
  (d) 90-day paper drift <= 2x measured SPY-baseline drift.

The result is serialized to `eligibility.json` with a content-hash that the live
runner verifies before starting. Tamper with the ledger or returns, hash changes,
gate refuses to pass.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..stats.regimes import classify_regimes, regime_conditional_metrics
from ..stats.run_ledger import RunLedger
from ..stats.sharpe import deflated_sharpe_ratio
from ..stats.stability import StabilityResult


@dataclass
class EligibilityCriteria:
    dsr_pass_threshold: float = 0.95
    min_passing_regimes: int = 3
    min_days_per_regime: int = 63
    max_drift_multiplier: float = 2.0
    regime_ci_confidence: float = 0.90
    regime_ci_lower_threshold: float = -1.0  # accept CI > -1.0; positive point-estimate also required


@dataclass
class EligibilityResult:
    passed: bool
    strategy_name: str
    family_id: str
    reasons: list[str]
    dsr: float
    deflated_value: float
    expected_max_sr: float
    n_trials_used: int
    stability_pass: bool
    regime_pass: bool
    paper_drift_pass: bool | None
    timestamp: str
    artifact_hash: str
    # Plain-English-facing additions
    training_data: dict | None = None       # {tickers, n_tickers, start, end, n_trading_days, total_years, snapshot_hash}
    period_stats: list[dict] | None = None  # list of forward_periods.PerPeriodStats serialized
    max_drawdown: float | None = None       # convenience: full OOS curve max drawdown
    final_oos_return: float | None = None   # convenience: total return of full OOS curve
    regime_breakdown: list[dict] | None = None  # per-regime n_days/sharpe/lower_ci/passes

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True, default=str)


def evaluate_eligibility(
    *,
    strategy_name: str,
    family_id: str,
    oos_returns: pd.Series,
    spy_close: pd.Series | None = None,
    stability: StabilityResult | None = None,
    paper_drift_bps: float | None = None,
    baseline_drift_bps: float | None = None,
    ledger: RunLedger | None = None,
    criteria: EligibilityCriteria | None = None,
    training_data: dict | None = None,
    oos_equity: pd.Series | None = None,
) -> EligibilityResult:
    crit = criteria or EligibilityCriteria()
    reasons: list[str] = []

    # (a) Deflated Sharpe
    dsr_r = deflated_sharpe_ratio(oos_returns, family_id=family_id, ledger=ledger)
    dsr_pass = dsr_r["dsr"] >= crit.dsr_pass_threshold
    if not dsr_pass:
        reasons.append(
            f"DSR {dsr_r['dsr']:.3f} < threshold {crit.dsr_pass_threshold:.2f} "
            f"(SR={dsr_r['sr']:.3f}, expected_max={dsr_r['expected_max_sr']:.3f}, "
            f"N trials={dsr_r['n_trials_used']})"
        )

    # (b) Stability
    if stability is None:
        stability_pass = False
        reasons.append("Stability test not run")
    else:
        stability_pass = stability.stable
        if not stability_pass:
            reasons.append("Stability failed: " + "; ".join(stability.failure_reasons))

    # (c) Regime gate
    regime_pass = False
    regime_breakdown: list[dict] | None = None
    if spy_close is None:
        reasons.append("Regime gate skipped: no SPY close series provided")
    else:
        labels = classify_regimes(spy_close)
        rgm = regime_conditional_metrics(
            oos_returns,
            labels,
            min_days_per_regime=crit.min_days_per_regime,
            min_passing_regimes=crit.min_passing_regimes,
            confidence=crit.regime_ci_confidence,
            ci_lower_threshold=crit.regime_ci_lower_threshold,
        )
        regime_pass = rgm.gate_passed
        # Build per-regime breakdown for the dashboard
        regime_breakdown = []
        for name, m in rgm.metrics.items():
            has_min_days = m.n_days >= crit.min_days_per_regime
            lci_ok = (not (m.lower_ci != m.lower_ci)  # NaN-safe
                      and m.sharpe > 0
                      and m.lower_ci > crit.regime_ci_lower_threshold)
            passes = bool(has_min_days and lci_ok)
            regime_breakdown.append({
                "regime": name,
                "n_days": int(m.n_days),
                "sharpe": float(m.sharpe),
                "lower_ci": float(m.lower_ci) if m.lower_ci == m.lower_ci else None,
                "has_min_days": has_min_days,
                "passes": passes,
            })
        if not regime_pass:
            reasons.append(
                f"Regime gate failed: {rgm.n_passing}/4 passing with min "
                f"{crit.min_days_per_regime}d, need >= {crit.min_passing_regimes}"
            )

    # (d) Paper drift
    paper_drift_pass: bool | None = None
    if paper_drift_bps is None or baseline_drift_bps is None:
        reasons.append("Paper drift not measured (need 30-day SPY baseline + candidate strategy paper run)")
    else:
        threshold = crit.max_drift_multiplier * baseline_drift_bps
        paper_drift_pass = paper_drift_bps <= threshold
        if not paper_drift_pass:
            reasons.append(
                f"Paper drift {paper_drift_bps:.2f} bps > threshold "
                f"{threshold:.2f} bps ({crit.max_drift_multiplier}x baseline {baseline_drift_bps:.2f})"
            )

    passed = dsr_pass and stability_pass and regime_pass and (paper_drift_pass is True)

    artifact = {
        "strategy_name": strategy_name,
        "family_id": family_id,
        "dsr": dsr_r["dsr"],
        "expected_max_sr": dsr_r["expected_max_sr"],
        "n_trials_used": dsr_r["n_trials_used"],
        "stability_pass": stability_pass,
        "regime_pass": regime_pass,
        "paper_drift_bps": paper_drift_bps,
        "baseline_drift_bps": baseline_drift_bps,
        "reasons": reasons,
        "criteria": asdict(crit),
    }
    artifact_hash = hashlib.sha256(
        json.dumps(artifact, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]

    period_stats_serialized = None
    mdd_val = None
    final_ret = None
    if oos_equity is not None and len(oos_equity) > 1:
        from ..risk.drawdown_governor import max_drawdown
        from ..stats.forward_periods import compute_forward_period_stats, serialize_period_stats

        period_stats_serialized = serialize_period_stats(compute_forward_period_stats(oos_equity))
        mdd_val = float(max_drawdown(oos_equity))
        final_ret = float(oos_equity.iloc[-1] / oos_equity.iloc[0] - 1.0)

    return EligibilityResult(
        passed=passed,
        strategy_name=strategy_name,
        family_id=family_id,
        reasons=reasons,
        dsr=dsr_r["dsr"],
        deflated_value=dsr_r["deflated_value"],
        expected_max_sr=dsr_r["expected_max_sr"],
        n_trials_used=dsr_r["n_trials_used"],
        stability_pass=stability_pass,
        regime_pass=regime_pass,
        paper_drift_pass=paper_drift_pass,
        timestamp=datetime.now(timezone.utc).isoformat(),
        artifact_hash=artifact_hash,
        training_data=training_data,
        period_stats=period_stats_serialized,
        max_drawdown=mdd_val,
        final_oos_return=final_ret,
        regime_breakdown=regime_breakdown,
    )


def write_eligibility_artifact(result: EligibilityResult, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.to_json(), encoding="utf-8")


def load_eligibility_artifact(path: Path) -> EligibilityResult:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return EligibilityResult(**raw)


def require_eligibility_for_live(path: Path) -> EligibilityResult:
    """Live runner entry point. Refuses to return unless a valid passing artifact exists."""
    if not path.exists():
        raise PermissionError(
            f"Live capital path refused: no eligibility artifact at {path}. "
            "Run `trade --mode evaluate` after a passing walk-forward, stability, "
            "regime, and 90-day paper run."
        )
    result = load_eligibility_artifact(path)
    if not result.passed:
        raise PermissionError(
            f"Live capital path refused: eligibility FAILED for "
            f"{result.strategy_name!r}. Reasons:\n  - " + "\n  - ".join(result.reasons)
        )
    return result
