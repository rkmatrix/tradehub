"""Run regime + multi-ticker + walk-forward analyses; print rankings; save CSVs."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from analysis.multi_ticker import run_multi_ticker
from analysis.regimes import run_regime_sweep
from analysis.walk_forward import walk_forward_all

OUT = Path(__file__).parent / "logs"
OUT.mkdir(parents=True, exist_ok=True)

TICKERS = ["SPY", "QQQ", "IWM", "AAPL", "NVDA", "TSLA"]

pd.options.display.float_format = "{:.3f}".format
pd.options.display.width = 200
pd.options.display.max_rows = 200


def _fmt_pct(x):
    return "n/a" if pd.isna(x) else f"{x*100:+.1f}%"


def _fmt_sharpe(x):
    return "n/a" if pd.isna(x) else f"{x:+.2f}"


def main():
    print("\n" + "=" * 80)
    print("  PART 1: REGIME SWEEP — does each strategy survive bear/bull/sideways?")
    print("=" * 80)
    regime_df = run_regime_sweep(TICKERS)
    regime_df.to_csv(OUT / "regimes.csv", index=False)

    pivot = regime_df.pivot_table(
        index=["strategy"], columns="regime",
        values="sharpe", aggfunc="mean",
    )
    print("\nAvg Sharpe across tickers, per regime:\n")
    print(pivot.round(2).to_string())

    print("\n" + "=" * 80)
    print("  PART 2: MULTI-TICKER (2010-2025) — which ticker each strategy likes")
    print("=" * 80)
    multi_df = run_multi_ticker(TICKERS, start="2010-01-01", end="2025-12-31")
    multi_df.to_csv(OUT / "multi_ticker.csv", index=False)

    pivot2 = multi_df.pivot_table(
        index="strategy", columns="ticker",
        values="sharpe", aggfunc="mean",
    )
    print("\nSharpe 2010-2025 per ticker:\n")
    print(pivot2.round(2).to_string())

    pivot3 = multi_df.pivot_table(
        index="strategy", columns="ticker",
        values="cagr", aggfunc="mean",
    )
    print("\nCAGR 2010-2025 per ticker:\n")
    print(pivot3.applymap(_fmt_pct).to_string())

    print("\n" + "=" * 80)
    print("  PART 3: WALK-FORWARD — does tuned strategy hold up out-of-sample?")
    print("=" * 80)
    print("(Tuning best param on prior 3 years, then evaluating on the next year. "
          "Doing this for years 2018-2025 = 8 OOS years per strategy.)\n")
    wf_df = walk_forward_all(["SPY", "QQQ", "AAPL"])
    wf_df.to_csv(OUT / "walk_forward.csv", index=False)

    summary = wf_df.groupby("strategy").agg(
        n=("oos_sharpe", "count"),
        is_sharpe_mean=("is_sharpe", "mean"),
        oos_sharpe_mean=("oos_sharpe", "mean"),
        oos_sharpe_min=("oos_sharpe", "min"),
        oos_sharpe_max=("oos_sharpe", "max"),
        oos_cagr_mean=("oos_cagr", "mean"),
        oos_maxdd_worst=("oos_maxdd", "min"),
    ).round(3)
    print("Walk-forward aggregate (SPY+QQQ+AAPL, years 2018-2025):\n")
    print(summary.to_string())

    print("\n  IS->OOS Sharpe degradation (positive = strategy held up; large negative = overfit):")
    summary["degradation"] = (summary["oos_sharpe_mean"] - summary["is_sharpe_mean"]).round(3)
    print(summary[["is_sharpe_mean", "oos_sharpe_mean", "degradation"]].to_string())

    print("\n" + "=" * 80)
    print("  FINAL RANKING — robustness across regimes + walk-forward")
    print("=" * 80)
    regime_rank = regime_df.dropna(subset=["sharpe"]).groupby("strategy").agg(
        avg_sharpe=("sharpe", "mean"),
        worst_sharpe=("sharpe", "min"),
        avg_cagr=("cagr", "mean"),
        worst_maxdd=("max_dd", "min"),
    ).round(3)
    wf_rank = wf_df.groupby("strategy").agg(
        oos_avg_sharpe=("oos_sharpe", "mean"),
        oos_worst_sharpe=("oos_sharpe", "min"),
    ).round(3)
    ranking = regime_rank.join(wf_rank)
    ranking["confidence_score"] = (
        ranking["avg_sharpe"].fillna(-99) * 0.3
        + ranking["worst_sharpe"].fillna(-99) * 0.3
        + ranking["oos_avg_sharpe"].fillna(-99) * 0.4
    ).round(3)
    print(ranking.sort_values("confidence_score", ascending=False).to_string())

    print(f"\nAll detailed CSVs saved in {OUT}\n")


if __name__ == "__main__":
    main()
