"""Read all eligibility artifacts and print a comparison table.

Usage: .venv/Scripts/python.exe scripts/summarize_evaluations.py
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

reports_dir = ROOT / "reports"
artifacts = sorted(reports_dir.glob("*/eligibility.json"), key=lambda p: p.stat().st_mtime, reverse=True)

# Group by strategy_name, keep most recent
latest: dict[str, dict] = {}
for p in artifacts:
    d = json.loads(p.read_text(encoding="utf-8"))
    name = d["strategy_name"]
    if name not in latest:
        d["_path"] = str(p)
        d["_mtime_short"] = p.stat().st_mtime
        latest[name] = d

# Print comparison table
print(f"{'Strategy':<32} {'Grade':<6} {'DSR':>7} {'Stab':>5} {'Reg':>4} {'PaperDrift':>10} {'OOS Ret':>10} {'Max DD':>8} {'Trials':>6}")
print("=" * 100)
for name in sorted(latest):
    d = latest[name]
    dsr_p = d['dsr'] >= 0.95
    passes = [dsr_p, d['stability_pass'], d['regime_pass'], d.get('paper_drift_pass') is True]
    n_eval = sum([True, True, True, d.get('paper_drift_pass') is not None])
    n_pass = sum(passes[:n_eval])
    grade = ('A' if n_pass == n_eval else 'B' if n_pass == n_eval-1 else 'C' if n_pass >= n_eval-2 else 'D' if n_pass >= 1 else 'F')
    dsr = f"{d['dsr']:.3f}"
    stab = "Y" if d['stability_pass'] else "N"
    reg = "Y" if d['regime_pass'] else "N"
    pd_pass = "Y" if d.get('paper_drift_pass') is True else ("N" if d.get('paper_drift_pass') is False else "-")
    ret = f"{(d.get('final_oos_return') or 0) * 100:+.1f}%" if d.get('final_oos_return') is not None else "-"
    mdd = f"{(d.get('max_drawdown') or 0) * 100:.1f}%" if d.get('max_drawdown') is not None else "-"
    trials = str(d['n_trials_used'])
    print(f"{name:<32} {grade:<6} {dsr:>7} {stab:>5} {reg:>4} {pd_pass:>10} {ret:>10} {mdd:>8} {trials:>6}")

print()
print("Regime breakdown for each strategy:")
print("=" * 100)
for name in sorted(latest):
    d = latest[name]
    rb = d.get('regime_breakdown')
    if not rb:
        continue
    print(f"\n  {name}:")
    by_regime = {r['regime']: r for r in rb}
    for reg in ('bull_low_vol', 'bull_high_vol', 'bear_low_vol', 'bear_high_vol'):
        r = by_regime.get(reg)
        if r is None:
            continue
        flag = "PASS" if r['passes'] else ("insufficient days" if not r['has_min_days'] else "FAIL")
        sharpe = r['sharpe']
        ci = r['lower_ci']
        days = r['n_days']
        ci_s = f"{ci:+.2f}" if ci is not None else "n/a"
        print(f"    {reg:>16}: sharpe={sharpe:+.2f}  lower_CI={ci_s}  n_days={days}  -> {flag}")

print()
print("Forward-test by period:")
print("=" * 100)
for name in sorted(latest):
    d = latest[name]
    ps = d.get('period_stats')
    if not ps:
        continue
    print(f"\n  {name}:")
    for p in ps:
        print(f"    {p['period_label']:>4} ({p['n_days']:>4} days): TR {p['total_return']*100:+6.1f}%  CAGR {p['cagr']*100:+5.1f}%  MDD {p['max_drawdown']*100:6.1f}%  Sharpe {p['sharpe']:.2f}  Win {p['pct_positive_months']*100:.0f}%")
