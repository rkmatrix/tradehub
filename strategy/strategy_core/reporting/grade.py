"""Confidence grading for non-quant readers.

Translates the four-gate eligibility check into a single A-F letter + 0-100 score
+ plain-English explanations of what passed and failed. The grade is **derived
from** eligibility, not a substitute for it — internally we still compute deflated
Sharpe, regime CIs, etc. But for the dashboard, this is the headline answer to:
"can I trust this strategy?"

Grade bands:
  A (90-100): all four gates pass; live capital is permitted by the gate
  B (75-89):  three gates pass; one weakness — usually NOT ready for live
  C (50-74):  two gates pass; significant concerns
  D (25-49):  one gate passes; do not deploy
  F (0-24):   no gates pass; likely overfit or no edge
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .eligibility import EligibilityResult


@dataclass
class GradeCheck:
    key: str            # "dsr" | "stability" | "regime" | "paper_drift"
    title: str          # plain-English label
    passed: bool | None # True / False / None for n/a
    detail: str         # 1-sentence explanation of the result
    why_it_matters: str # 1-sentence explanation of what this gate guards against


@dataclass
class ConfidenceGrade:
    letter: str  # "A" through "F"
    score: int   # 0-100
    headline: str  # one-sentence verdict to lead with
    checks: list[GradeCheck]
    n_passed: int
    n_evaluated: int  # excludes "n/a" gates
    eligibility_passed: bool

    def to_dict(self) -> dict:
        d = asdict(self)
        d["checks"] = [asdict(c) for c in self.checks]
        return d


def _check_dsr(e: EligibilityResult) -> GradeCheck:
    passed = e.dsr >= 0.95
    if passed:
        detail = f"Deflated Sharpe is {e.dsr:.2f} — performance survives a multiple-comparisons penalty across {e.n_trials_used} trial(s)."
    else:
        detail = (
            f"Deflated Sharpe is only {e.dsr:.2f} (needs ≥ 0.95). "
            f"With {e.n_trials_used} trial(s), the observed Sharpe is too close to what you'd expect "
            f"from picking the best of many random strategies."
        )
    return GradeCheck(
        key="dsr",
        title="Performance is real, not data-mining luck",
        passed=passed,
        detail=detail,
        why_it_matters="If you test 100 strategy variants, the best one will *look* great by chance alone. This check adjusts for that.",
    )


def _check_stability(e: EligibilityResult) -> GradeCheck:
    if e.stability_pass:
        detail = "Performance holds when each parameter is perturbed by ±10%."
    else:
        detail = "Performance collapses when parameters change slightly — fit to specific values, not a real pattern."
    return GradeCheck(
        key="stability",
        title="Robust to small parameter changes",
        passed=e.stability_pass,
        detail=detail,
        why_it_matters="An honest strategy doesn't need exact magic numbers. An overfit one breaks the moment you nudge them.",
    )


def _check_regime(e: EligibilityResult) -> GradeCheck:
    if e.regime_pass:
        detail = "Performs with statistical confidence in at least 3 of 4 market regimes (bull/bear × high-vol/low-vol)."
    else:
        detail = "Concentrated performance — wins in some market conditions but not others. Likely vulnerable to regime change."
    return GradeCheck(
        key="regime",
        title="Works across different market conditions",
        passed=e.regime_pass,
        detail=detail,
        why_it_matters="A 'real edge' should make money in more than one type of market. One-regime ponies tend to give back gains when the regime shifts.",
    )


def _check_paper_drift(e: EligibilityResult) -> GradeCheck:
    if e.paper_drift_pass is None:
        return GradeCheck(
            key="paper_drift",
            title="Live execution matches the backtest",
            passed=None,
            detail="Not yet measured — needs a 90-day paper-trading run after the SPY baseline calibration.",
            why_it_matters="Backtests assume frictionless fills. Real-world slippage and timing always differ — this measures the gap.",
        )
    if e.paper_drift_pass:
        detail = "Paper-trading P&L tracks the backtest within the calibrated tolerance."
    else:
        detail = "Paper-trading P&L diverges from the backtest — execution slippage is eating the expected edge."
    return GradeCheck(
        key="paper_drift",
        title="Live execution matches the backtest",
        passed=e.paper_drift_pass,
        detail=detail,
        why_it_matters="Backtests assume frictionless fills. Real-world slippage and timing always differ — this measures the gap.",
    )


def _letter_and_score(n_passed: int, n_evaluated: int, e: EligibilityResult) -> tuple[str, int]:
    if n_evaluated == 0:
        return "F", 0
    ratio = n_passed / n_evaluated
    if ratio >= 1.0:
        # All-pass band: score 90-100 based on DSR strength
        score = 90 + int(min(10, max(0, (e.dsr - 0.95) * 200)))
        return "A", min(100, score)
    if ratio >= 0.75:
        return "B", 75 + int((n_passed / n_evaluated - 0.75) * 60)
    if ratio >= 0.50:
        return "C", 50 + int((n_passed / n_evaluated - 0.50) * 100)
    if ratio >= 0.25:
        return "D", 25 + int((n_passed / n_evaluated - 0.25) * 100)
    return "F", int(ratio * 100)


def grade_eligibility(e: EligibilityResult) -> ConfidenceGrade:
    checks = [_check_dsr(e), _check_stability(e), _check_regime(e), _check_paper_drift(e)]
    evaluated = [c for c in checks if c.passed is not None]
    passed = [c for c in evaluated if c.passed]
    letter, score = _letter_and_score(len(passed), len(evaluated), e)

    if e.passed:
        headline = "✓ This strategy is cleared for live capital under the v1 eligibility gate."
    elif len(passed) == len(evaluated) - 1 and len(evaluated) > 0:
        weakness = next((c.title for c in evaluated if not c.passed), "one check")
        headline = f"Almost ready — one weakness: {weakness.lower()}."
    elif len(passed) == 0:
        headline = "Do not deploy. The strategy fails every confidence check we run."
    else:
        headline = f"Not ready — {len(passed)} of {len(evaluated)} confidence checks pass."

    return ConfidenceGrade(
        letter=letter,
        score=score,
        headline=headline,
        checks=checks,
        n_passed=len(passed),
        n_evaluated=len(evaluated),
        eligibility_passed=e.passed,
    )
