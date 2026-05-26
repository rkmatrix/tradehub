"""Parameter-stability test.

Perturb each hyperparameter by +/-pct on one axis at a time and re-run. A strategy
whose Sharpe collapses on small perturbations was fit to noise, not edge.

`is_stable` returns True iff: (a) baseline Sharpe > 0, AND (b) no perturbed Sharpe
falls below `collapse_threshold * baseline_sharpe`. Defaults: 10% perturbation,
collapse threshold of 50% (i.e., a perturbed Sharpe ≥ baseline/2 passes).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from .sharpe import sharpe_ratio


@dataclass
class StabilityResult:
    baseline_sharpe: float
    perturbed: dict[str, dict[float, float]]  # {param_name: {new_value: sharpe}}
    stable: bool
    failure_reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "baseline_sharpe": self.baseline_sharpe,
            "perturbed": self.perturbed,
            "stable": self.stable,
            "failure_reasons": self.failure_reasons,
        }


def perturb_int(value: int, pct: float = 0.10) -> list[int]:
    delta = max(1, int(round(value * pct)))
    candidates = sorted({max(1, value - delta), value + delta})
    return [c for c in candidates if c != value]


def perturb_float(value: float, pct: float = 0.10) -> list[float]:
    return [value * (1 - pct), value * (1 + pct)]


def parameter_stability(
    baseline_returns: pd.Series,
    *,
    baseline_params: dict[str, float | int],
    run_with_params: Callable[[dict[str, float | int]], pd.Series],
    perturb_pct: float = 0.10,
    collapse_threshold: float = 0.50,
) -> StabilityResult:
    """Run the strategy at perturbed hyperparameters and check Sharpe robustness.

    `run_with_params(params)` is a closure that takes a hyperparameter dict and
    returns a return Series (the engine's strategy returns for that config).

    Only params with numeric (int/float) values are perturbed. Booleans/strings are
    skipped.
    """
    baseline_sr = sharpe_ratio(baseline_returns)
    perturbed_results: dict[str, dict[float, float]] = {}
    failure_reasons: list[str] = []

    for pname, pval in baseline_params.items():
        if isinstance(pval, bool):
            continue
        if isinstance(pval, int):
            candidates = perturb_int(pval, perturb_pct)
        elif isinstance(pval, float):
            candidates = perturb_float(pval, perturb_pct)
        else:
            continue
        per_param: dict[float, float] = {}
        for new_val in candidates:
            params = {**baseline_params, pname: new_val}
            try:
                rets = run_with_params(params)
                sr = sharpe_ratio(rets)
            except Exception as e:  # noqa: BLE001
                failure_reasons.append(f"{pname}={new_val} raised {type(e).__name__}: {e}")
                continue
            per_param[float(new_val)] = sr
            if baseline_sr > 0 and sr < collapse_threshold * baseline_sr:
                failure_reasons.append(
                    f"{pname}={new_val} collapsed Sharpe to {sr:.3f} (baseline {baseline_sr:.3f}, threshold {collapse_threshold * baseline_sr:.3f})"
                )
        perturbed_results[pname] = per_param

    stable = baseline_sr > 0 and len(failure_reasons) == 0
    return StabilityResult(
        baseline_sharpe=baseline_sr,
        perturbed=perturbed_results,
        stable=stable,
        failure_reasons=failure_reasons,
    )
