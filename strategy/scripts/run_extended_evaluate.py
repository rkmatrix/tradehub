#!/usr/bin/env python
"""Evaluate all three-asset strategies on the extended (1962-2026) dataset.

Usage:
  python scripts/run_extended_evaluate.py [--force-rebuild] [--start 1962-01-02]

This script:
  1. Builds (or loads) the extended synthetic SPY/TLT/GLD snapshot
  2. Runs walk-forward evaluation for each strategy
  3. Saves eligibility artifacts to reports/<strategy>_extended_<timestamp>/
  4. Prints a side-by-side comparison table

Run once after cloning / whenever new data is desired.  Subsequent runs are fast
because raw FRED / Yahoo downloads are cached to .cache/extended_raw/.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    _env = ROOT / ".env"
    if _env.exists():
        load_dotenv(_env, override=False)
except ImportError:
    pass

from strategy_core.backtest.engine import EngineConfig
from strategy_core.backtest.walkforward import WalkForwardConfig, run_walkforward
from strategy_core.data.equity_provider import EquityDataProvider
from strategy_core.data.synthetic import build_extended_snapshot, EXTENDED_START
from strategy_core.reporting.eligibility import evaluate_eligibility, write_eligibility_artifact
from strategy_core.reporting.grade import grade_eligibility
from strategy_core.stats.run_ledger import RunLedger
from strategy_core.stats.stability import parameter_stability
from strategy_core.strategy.registry import get_strategy

STRATEGIES_3A = [
    "all_weather_3a",
    "risk_parity_3a",
    "risk_parity_3a_voltarget",
]

CACHE_DIR = ROOT / ".cache" / "snapshots"
RAW_DIR = ROOT / ".cache" / "extended_raw"
REPORTS_DIR = ROOT / "reports"
LEDGER_PATH = ROOT / "run_ledger.jsonl"


def _run_id(strategy_name: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{strategy_name}_extended_{ts}"


def evaluate_one(strategy_name: str, snap, *, train_years: float, test_years: float) -> dict:
    """Run full walk-forward + eligibility for one strategy. Returns summary dict."""
    strat_cls = get_strategy(strategy_name)
    strategy = strat_cls()
    ledger = RunLedger(str(LEDGER_PATH))
    sweep_id = _run_id(strategy_name)

    # Determine the first date when ALL required tickers have data, so walk-forward
    # training windows start after every ticker has a valid price history.
    close_panel = snap.get_close_panel()
    ticker_first_valid: list[pd.Timestamp] = []
    for ticker in strategy.UNIVERSE:
        if ticker in close_panel.columns:
            valid_dates = close_panel[ticker].dropna().index
            if len(valid_dates) > 0:
                ticker_first_valid.append(valid_dates[0])
    wf_start: pd.Timestamp | None = max(ticker_first_valid) if ticker_first_valid else None
    if wf_start is not None:
        wf_start_str = str(wf_start.date())
        print(f"  Walk-forward start aligned to {wf_start_str} (latest ticker inception)", flush=True)

    cfg = WalkForwardConfig(
        train_years=train_years,
        test_years=test_years,
        step_years=1.0,
        engine_config=EngineConfig(),
    )
    print(f"  Running walk-forward ({cfg.train_years}y train / {cfg.test_years}y test)…", flush=True)
    wf = run_walkforward(strat_cls, snap, config=cfg, ledger=ledger, sweep_id=sweep_id, start=wf_start)
    oos_returns = wf.stitched_equity.pct_change().dropna()

    if len(oos_returns) < 63:
        return {"strategy": strategy_name, "error": "too few OOS returns"}

    spy_close = snap.get_bars("SPY", adjusted=True)["Close"]

    # Parameter stability (skip for strategies with no numeric ctor params)
    import inspect
    sig = inspect.signature(strat_cls.__init__)
    numeric_params = {
        k: v for k, v in strategy.metadata().items()
        if k in sig.parameters and isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    stab = None
    if numeric_params:
        try:
            def run_with_params(params):
                inst = strat_cls(**{k: v for k, v in params.items() if k in sig.parameters})
                r = __import__(
                    "strategy_core.backtest.engine", fromlist=["run_backtest"]
                ).run_backtest(inst, snap, config=EngineConfig())
                return r.equity_curve.pct_change().dropna()
            stab = parameter_stability(oos_returns, baseline_params=numeric_params, run_with_params=run_with_params)
        except Exception as e:  # noqa: BLE001
            print(f"    WARN: stability: {e}")

    d0, d1 = snap.date_range()
    n_bars = len(snap.get_close_panel().index)
    training_data = {
        "tickers": list(strategy.UNIVERSE),
        "n_tickers": len(strategy.UNIVERSE),
        "start_date": str(d0.date()),
        "end_date": str(d1.date()),
        "n_trading_days": n_bars,
        "total_years": round((d1 - d0).days / 365.25, 2),
        "snapshot_hash": snap.hash,
        "data_source": "extended_synthetic + yfinance",
        "walkforward_train_years": train_years,
        "walkforward_test_years": test_years,
    }

    result = evaluate_eligibility(
        strategy_name=strategy_name,
        family_id=getattr(strategy, "FAMILY_ID", strategy_name),
        oos_returns=oos_returns,
        spy_close=spy_close,
        stability=stab,
        ledger=ledger,
        training_data=training_data,
        oos_equity=wf.stitched_equity if len(wf.stitched_equity) > 1 else None,
    )

    grade = grade_eligibility(result)

    out_dir = REPORTS_DIR / sweep_id
    out_dir.mkdir(parents=True, exist_ok=True)
    write_eligibility_artifact(result, out_dir / "eligibility.json")
    if len(wf.stitched_equity) > 1:
        try:
            wf.stitched_equity.to_frame("equity").to_parquet(out_dir / "oos_equity.parquet")
        except Exception:  # noqa: BLE001
            pass

    # Bear+high-vol regime detail
    bear_hv = None
    if result.regime_breakdown:
        for r in result.regime_breakdown:
            if r["regime"] == "bear_high_vol":
                bear_hv = r
                break

    total_return = result.final_oos_return or 0.0
    return {
        "strategy": strategy_name,
        "grade": grade.letter,
        "dsr": result.dsr,
        "passed": result.passed,
        "oos_return_pct": round(total_return * 100, 1),
        "max_dd_pct": round((result.max_drawdown or 0.0) * 100, 1),
        "bear_hv_sharpe": round(bear_hv["sharpe"], 2) if bear_hv else None,
        "bear_hv_ci_lower": round(bear_hv["lower_ci"], 2) if bear_hv else None,
        "bear_hv_n_days": bear_hv["n_days"] if bear_hv else 0,
        "regime_pass": result.regime_pass,
        "artifact": str(out_dir / "eligibility.json"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate 3-asset strategies on extended 1962+ history")
    ap.add_argument("--start", default=EXTENDED_START)
    ap.add_argument("--end", default=None)
    ap.add_argument("--train-years", type=float, default=10.0)
    ap.add_argument("--test-years", type=float, default=2.0)
    ap.add_argument("--force-rebuild", action="store_true")
    ap.add_argument("--strategies", default=",".join(STRATEGIES_3A))
    args = ap.parse_args()

    strategies = [s.strip() for s in args.strategies.split(",")]

    print(f"\n{'='*65}")
    print(f"  Extended Evaluation: {args.start} → {args.end or 'today'}")
    print(f"  Walk-forward: {args.train_years}y train / {args.test_years}y test")
    print(f"{'='*65}\n")

    # Build / load the extended snapshot once (shared by all strategies)
    print("Building extended SPY/TLT/GLD snapshot…")
    snap = build_extended_snapshot(
        cache_dir=CACHE_DIR,
        extended_raw_dir=RAW_DIR,
        start=args.start,
        end=args.end,
        force=args.force_rebuild,
    )
    d0, d1 = snap.date_range()
    print(f"Snapshot: {snap.hash} — {d0.date()} → {d1.date()} ({(d1-d0).days/365.25:.1f} yrs)\n")

    results = []
    for strat in strategies:
        print(f"── {strat} ──")
        try:
            summary = evaluate_one(strat, snap, train_years=args.train_years, test_years=args.test_years)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            summary = {"strategy": strat, "error": str(e)}
        results.append(summary)
        if "error" not in summary:
            print(
                f"  Grade={summary['grade']}  DSR={summary['dsr']:.3f}  "
                f"OOS={summary['oos_return_pct']:+.0f}%  DD={summary['max_dd_pct']:.1f}%  "
                f"bear_hv_sharpe={summary['bear_hv_sharpe']}  "
                f"bear_hv_CI_lower={summary['bear_hv_ci_lower']}  "
                f"regime_pass={summary['regime_pass']}"
            )
        else:
            print(f"  ERROR: {summary['error']}")
        print()

    # Summary table
    print(f"\n{'─'*85}")
    print(f"  {'Strategy':<30} {'Grade':>5} {'DSR':>6} {'OOS%':>8} {'MaxDD%':>7} "
          f"{'BH_Sharpe':>9} {'BH_CI_lo':>8} {'Regime':>7}")
    print(f"{'─'*85}")
    for s in results:
        if "error" in s:
            print(f"  {s['strategy']:<30} ERROR: {s['error']}")
            continue
        print(
            f"  {s['strategy']:<30} {s['grade']:>5} {s['dsr']:>6.3f} "
            f"{s['oos_return_pct']:>+8.0f} {s['max_dd_pct']:>7.1f} "
            f"{str(s['bear_hv_sharpe']):>9} {str(s['bear_hv_ci_lower']):>8} "
            f"{'PASS' if s['regime_pass'] else 'FAIL':>7}"
        )
    print(f"{'─'*85}\n")

    # Save summary JSON
    summary_path = REPORTS_DIR / f"extended_eval_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}.json"
    summary_path.parent.mkdir(exist_ok=True)
    summary_path.write_text(json.dumps({"results": results, "snapshot_hash": snap.hash}, indent=2))
    print(f"Summary saved: {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
