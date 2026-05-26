"""Markdown + PNG report generator.

A single `generate_report()` function takes a `ReportInput` and writes:
  - `report.md` (Markdown with embedded PNG references)
  - `equity_*.png`, `drawdown_*.png`, optional regime-bar chart PNG

Designed to be parseable both for human reading and for downstream tools (the
eligibility gate consumes the same dataclasses, not the rendered Markdown).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")  # noqa: E402  no display server needed
import matplotlib.pyplot as plt  # noqa: E402

from ..backtest.engine import BacktestResult
from ..backtest.walkforward import WalkForwardResult
from ..risk.drawdown_governor import drawdown_series, max_drawdown
from ..stats.regimes import classify_regimes, regime_conditional_metrics
from ..stats.run_ledger import RunLedger
from ..stats.sharpe import (
    deflated_sharpe_ratio,
    probabilistic_sharpe_ratio,
    sharpe_lower_ci,
    sharpe_ratio,
)
from ..stats.stability import StabilityResult


@dataclass
class ReportInput:
    strategy_name: str
    family_id: str
    snapshot_hash: str
    in_sample_result: BacktestResult | None = None
    walkforward_result: WalkForwardResult | None = None
    spy_close: pd.Series | None = None
    stability: StabilityResult | None = None
    paper_drift_bps: float | None = None
    drift_threshold_bps: float | None = None
    ledger: RunLedger | None = None
    extra: dict = field(default_factory=dict)


def _save_equity_curve(equity: pd.Series, path: Path, title: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(equity.index, equity.values, linewidth=1.2)
    ax.set_title(title)
    ax.set_ylabel("Equity ($)")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def _save_drawdown(equity: pd.Series, path: Path, title: str) -> None:
    dd = drawdown_series(equity)
    fig, ax = plt.subplots(figsize=(10, 3))
    ax.fill_between(dd.index, dd.values, 0, color="tab:red", alpha=0.4)
    ax.set_title(title)
    ax.set_ylabel("Drawdown")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def generate_report(input: ReportInput, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    md: list[str] = []
    md.append(f"# Strategy Report: {input.strategy_name}")
    md.append("")
    md.append(f"- Family: `{input.family_id}`")
    md.append(f"- Snapshot: `{input.snapshot_hash}`")
    md.append(f"- Generated: {datetime.now(timezone.utc).isoformat()}")
    md.append("")

    if input.in_sample_result is not None:
        eq = input.in_sample_result.equity_curve
        rets = eq.pct_change().dropna()
        sr = sharpe_ratio(rets)
        mdd = max_drawdown(eq)
        tr = float(eq.iloc[-1] / eq.iloc[0] - 1.0)
        md.append("## In-sample backtest")
        md.append(f"- Period: {eq.index[0].date()} → {eq.index[-1].date()}")
        md.append(f"- Total return: **{tr * 100:.2f}%**")
        md.append(f"- Annualized Sharpe: **{sr:.3f}**")
        md.append(f"- Max drawdown: {mdd * 100:.2f}%")
        md.append(f"- Number of trades: {input.in_sample_result.n_trades}")
        md.append(f"- Total costs: ${input.in_sample_result.cost_total:,.2f}")
        md.append("")
        _save_equity_curve(eq, output_dir / "equity_in_sample.png", "In-Sample Equity Curve")
        _save_drawdown(eq, output_dir / "drawdown_in_sample.png", "In-Sample Drawdown")
        md.append("![Equity](equity_in_sample.png)")
        md.append("")
        md.append("![Drawdown](drawdown_in_sample.png)")
        md.append("")

    if input.walkforward_result is not None and len(input.walkforward_result.stitched_equity) > 1:
        wf = input.walkforward_result
        eq = wf.stitched_equity
        rets = eq.pct_change().dropna()
        sr = sharpe_ratio(rets)
        psr = probabilistic_sharpe_ratio(rets)
        dsr_r = deflated_sharpe_ratio(rets, family_id=input.family_id, ledger=input.ledger)
        mdd = max_drawdown(eq)
        lci = sharpe_lower_ci(rets, confidence=0.95)

        md.append("## Walk-forward (stitched OOS)")
        md.append(f"- N folds: {wf.metadata['n_folds']}")
        md.append(f"- Period: {eq.index[0].date()} → {eq.index[-1].date()}")
        md.append(f"- Annualized Sharpe: **{sr:.3f}** (lower 95% CI: {lci:.3f})")
        md.append(f"- Probabilistic Sharpe (vs 0): {psr:.3f}")
        md.append(f"- Expected max-of-N Sharpe (deflation): {dsr_r['expected_max_sr']:.3f}")
        md.append(f"- **Deflated Sharpe (probability): {dsr_r['dsr']:.3f}** (pass threshold 0.95)")
        md.append(f"- Deflated value (SR − SR_max): {dsr_r['deflated_value']:.3f}")
        md.append(f"- N trials in ledger: {dsr_r['n_trials_used']}")
        md.append(f"- Max drawdown: {mdd * 100:.2f}%")
        md.append("")
        _save_equity_curve(eq, output_dir / "equity_walkforward.png", "Walk-Forward Stitched OOS")
        _save_drawdown(eq, output_dir / "drawdown_walkforward.png", "Walk-Forward Drawdown")
        md.append("![WF Equity](equity_walkforward.png)")
        md.append("")
        md.append("![WF Drawdown](drawdown_walkforward.png)")
        md.append("")

        if input.spy_close is not None:
            labels = classify_regimes(input.spy_close)
            rgm = regime_conditional_metrics(rets, labels)
            md.append("### Regime-conditional performance")
            md.append(
                f"- Gate: **{'PASS' if rgm.gate_passed else 'FAIL'}** "
                f"({rgm.n_passing}/4 regimes with lower 95% CI > 0, need >={rgm.min_passing_regimes}; "
                f"{rgm.n_with_min_days}/4 with min {rgm.min_days_per_regime} days)"
            )
            md.append("")
            md.append("| Regime | N days | Sharpe | Lower 95% CI |")
            md.append("|---|---|---|---|")
            for name, m in rgm.metrics.items():
                lci_s = "n/a" if pd.isna(m.lower_ci) else f"{m.lower_ci:.3f}"
                md.append(f"| {name} | {m.n_days} | {m.sharpe:.3f} | {lci_s} |")
            md.append("")

    if input.stability is not None:
        md.append("## Parameter stability")
        md.append(f"- Baseline Sharpe: {input.stability.baseline_sharpe:.3f}")
        md.append(f"- Stable: **{'YES' if input.stability.stable else 'NO'}**")
        if input.stability.failure_reasons:
            md.append("")
            md.append("**Failures:**")
            for r in input.stability.failure_reasons:
                md.append(f"- {r}")
        md.append("")

    if input.paper_drift_bps is not None and input.drift_threshold_bps is not None:
        passing = input.paper_drift_bps <= input.drift_threshold_bps
        md.append("## Paper-trading reconciliation")
        md.append(f"- Mean daily drift: {input.paper_drift_bps:.2f} bps")
        md.append(f"- Threshold: {input.drift_threshold_bps:.2f} bps")
        md.append(f"- Status: **{'PASS' if passing else 'FAIL'}**")
        md.append("")

    out_path = output_dir / "report.md"
    out_path.write_text("\n".join(md), encoding="utf-8")
    return out_path
