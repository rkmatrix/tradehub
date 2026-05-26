"""Pull yfinance data for the full S&P 500 historical union from 2005-01-01 to today.

Tolerates per-ticker failures (delisted names, ticker changes, yfinance hiccups).
The resulting snapshot is the source for dynamic-universe strategies like MomentumSP500.

Run from project root:
    .venv/Scripts/python.exe scripts/snapshot_sp500_extended.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from strategy_core.data.equity_provider import EquityDataProvider
from strategy_core.data.sp500_history.membership import full_union_universe

import pandas as pd

START = "2005-01-01"
END = pd.Timestamp.today().strftime("%Y-%m-%d")

tickers = list(full_union_universe(START, END))
print(f"Snapshotting {len(tickers)} tickers from {START} to {END}")
print(f"First 5: {tickers[:5]}")
print(f"Last 5:  {tickers[-5:]}")
print()

provider = EquityDataProvider(cache_dir=".cache/snapshots")
t0 = time.time()
try:
    snap = provider.fetch_and_snapshot(
        tickers, START, END,
        allow_failures=True,
        min_success_count=300,
        progress_every=25,
    )
except Exception as e:
    print(f"FATAL: {e}")
    raise

elapsed = time.time() - t0
manifest = snap.manifest()
print()
print(f"=== Snapshot complete in {elapsed/60:.1f} min ===")
print(f"  Hash:                {snap.hash}")
print(f"  Successful tickers:  {len(manifest['tickers'])}")
print(f"  Failed tickers:      {len(manifest.get('failed_tickers', []))}")
print(f"  Snapshot directory:  {snap.snapshot_dir}")
print()
if manifest.get('failed_tickers'):
    print("Sample failures:")
    for f in manifest['failed_tickers'][:10]:
        print(f"  - {f['ticker']}: {f['reason'][:60]}")
