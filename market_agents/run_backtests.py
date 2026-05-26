"""Run all 3 agents on the same window and print a comparison + save an equity-curve PNG."""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from config import BacktestConfig
from strategies.overnight_gap import run_overnight_gap
from strategies.rsi2_meanrev import run_rsi2
from strategies.wheel import run_wheel

OUTPUT_DIR = Path(__file__).parent / "logs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def main(ticker: str = "SPY") -> None:
    cfg = BacktestConfig()

    print(f"\nBacktesting {ticker} | {cfg.start} -> {cfg.end} | starting cash ${cfg.starting_cash:,.0f}\n")

    results = [
        run_overnight_gap(ticker, cfg),
        run_rsi2(ticker, cfg),
        run_wheel(ticker, cfg),
    ]

    for r in results:
        print(r.summary())

    # Side-by-side stat table
    rows = []
    for r in results:
        rows.append({
            "strategy": r.name.split("[")[0].strip(),
            "trades": r.stats["n_trades"],
            "win%": f"{r.stats['win_rate']:.0%}",
            "CAGR": f"{r.stats['cagr']:.1%}",
            "vol": f"{r.stats['vol']:.1%}",
            "Sharpe": f"{r.stats['sharpe']:.2f}",
            "maxDD": f"{r.stats['max_dd']:.1%}",
            "exposure": f"{r.stats['exposure']:.0%}",
        })
    table = pd.DataFrame(rows)
    print("\n" + table.to_string(index=False))

    # Equity curves
    fig, ax = plt.subplots(figsize=(11, 6))
    for r in results:
        norm = r.equity / r.equity.iloc[0]
        ax.plot(norm.index, norm.values, label=r.name.split("[")[0].strip(), linewidth=1.5)
    # Buy-and-hold benchmark
    from data import get_history
    px = get_history(ticker, cfg.start, cfg.end)
    bh = px["close"] / px["close"].iloc[0]
    ax.plot(bh.index, bh.values, label=f"Buy & Hold {ticker}", linestyle="--", color="gray", linewidth=1)

    ax.set_title(f"Trading agents backtest: {ticker}  ({cfg.start} -> {cfg.end})")
    ax.set_ylabel("Equity (normalized to 1.0)")
    ax.legend(loc="upper left")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    out = OUTPUT_DIR / f"equity_curves_{ticker}.png"
    fig.savefig(out, dpi=120)
    print(f"\nEquity curve saved -> {out}")


if __name__ == "__main__":
    main("SPY")
