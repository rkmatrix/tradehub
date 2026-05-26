"""Re-evaluate all real strategies on the extended 2005-2026 window after the
S&P 500 union snapshot completes. Tests whether the regime gate now passes given
20+ years of OOS data covering multiple bear regimes (2008, 2011, 2018, 2020, 2022).

Run from project root after the snapshot script finishes:
    .venv/Scripts/python.exe scripts/reeval_extended.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
trade = str(ROOT / ".venv" / "Scripts" / "trade.exe")

STRATEGIES = [
    "momentum_12_1",
    "mean_reversion_5d",
    "low_volatility",
    "ensemble_mom_meanrev",
    "momentum_sp500",
    "regime_switcher",
]

START = "2005-01-01"
END = "2026-05-19"
TRAIN_YEARS = "5"
TEST_YEARS = "1"
STEP_YEARS = "1"

for s in STRATEGIES:
    print(f"\n{'=' * 78}\nEvaluating {s}\n{'=' * 78}")
    cmd = [
        trade, "--mode", "evaluate",
        "--strategy", s,
        "--start", START, "--end", END,
        "--train-years", TRAIN_YEARS,
        "--test-years", TEST_YEARS,
        "--step-years", STEP_YEARS,
        "--paper-drift-bps", "18",
        "--baseline-drift-bps", "12",
    ]
    print(" ".join(cmd))
    rc = subprocess.call(cmd)
    print(f"[{s}] exit code: {rc}")
