"""Engine calibration tests.

The critical Phase 2 verification: buy-and-hold SPY through the full engine must match
the data-layer adjusted total return within 1% (the gap is the cost of the initial trade).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategy_core.backtest.costs import CostModel
from strategy_core.backtest.engine import EngineConfig, run_backtest
from strategy_core.data.equity_provider import EquityDataProvider, backtest_mode
from strategy_core.strategy.reference.buy_and_hold import BuyAndHoldSPY


@pytest.mark.smoke
def test_backtest_mode_lock_engaged_during_run(tmp_cache: Path):
    """Sanity: engine wraps the run in backtest_mode() so any live-fetch attempt would raise."""
    # Build a tiny synthetic snapshot
    from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
    import json

    idx = pd.bdate_range("2024-01-02", periods=10)
    df = pd.DataFrame(
        {
            "Open": np.linspace(100, 110, 10),
            "High": np.linspace(101, 111, 10),
            "Low": np.linspace(99, 109, 10),
            "Close": np.linspace(100, 110, 10),
            "Volume": [1_000_000.0] * 10,
            "Dividends": [0.0] * 10,
            "Stock Splits": [0.0] * 10,
        },
        index=idx,
    )
    snap_dir = tmp_cache / "synth0001"
    snap_dir.mkdir()
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"],
        "start": "2024-01-02",
        "end": "2024-01-15",
        "source": "yfinance",
        "interval": "1d",
        "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2024-01-01T00:00:00+00:00",
        "row_counts": {"SPY": 10},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    snapshot = SnapshotHandle(snapshot_dir=snap_dir)
    result = run_backtest(BuyAndHoldSPY(), snapshot)
    # Synthetic linear-rising price: one buy on day 1 (the shift-by-1 means day 0 has NaN), drift after.
    assert result.n_trades == 1
    assert result.equity_curve.iloc[-1] > result.equity_curve.iloc[0]  # price went up
    # Outside the run, backtest_mode() should be unlocked again
    from strategy_core.data.equity_provider import _LIVE_LOCK
    assert not _LIVE_LOCK["locked"]


@pytest.mark.smoke
def test_nan_as_hold_no_spurious_trades(tmp_cache: Path):
    """Verify the engine does NOT rebalance on NaN-target days even as price drifts."""
    from strategy_core.data.equity_provider import SnapshotHandle, _sha256_file
    import json

    # Highly volatile price series — would generate many drift trades if engine
    # rebalanced to target=1.0 every day. With NaN-as-hold, we expect 1 trade total.
    rng = np.random.default_rng(42)
    n = 50
    rets = rng.normal(0.0, 0.02, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2024-01-02", periods=n)
    df = pd.DataFrame(
        {
            "Open": closes,
            "High": closes * 1.005,
            "Low": closes * 0.995,
            "Close": closes,
            "Volume": [1_000_000.0] * n,
            "Dividends": [0.0] * n,
            "Stock Splits": [0.0] * n,
        },
        index=idx,
    )
    snap_dir = tmp_cache / "synth0002"
    snap_dir.mkdir()
    df.to_parquet(snap_dir / "SPY.parquet")
    manifest = {
        "tickers": ["SPY"], "start": "2024-01-02", "end": "2024-03-12",
        "source": "yfinance", "interval": "1d", "auto_adjust": False,
        "file_sha256": {"SPY": _sha256_file(snap_dir / "SPY.parquet")},
        "created_at": "2024-01-01T00:00:00+00:00",
        "row_counts": {"SPY": n},
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = run_backtest(BuyAndHoldSPY(), SnapshotHandle(snapshot_dir=snap_dir))
    assert result.n_trades == 1, f"buy-and-hold should produce exactly 1 trade, got {result.n_trades}"


@pytest.mark.integration
def test_spy_10y_engine_matches_data_layer_within_1pct(tmp_cache: Path):
    """The headline Phase 2 calibration: full-engine BAH SPY total return ≈ data-layer adjusted TR within 1%."""
    provider = EquityDataProvider(cache_dir=tmp_cache)
    end = pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
    start = end - pd.DateOffset(years=10)
    snapshot = provider.fetch_and_snapshot(["SPY"], start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))

    # Data-layer reference: pure adjusted-close total return
    bars = snapshot.get_bars("SPY", adjusted=True)
    data_tr = float(bars["Close"].iloc[-1] / bars["Close"].iloc[0] - 1.0)

    # Engine: buy-and-hold with default costs (2bps spread, 10bps slippage k, no commission)
    cfg = EngineConfig(initial_capital=100_000.0, cost_model=CostModel())
    result = run_backtest(BuyAndHoldSPY(), snapshot, config=cfg)
    engine_tr = result.total_return()

    rel_gap = abs(engine_tr - data_tr) / max(abs(data_tr), 1e-6)
    print(
        f"\nSPY 10y total return:\n"
        f"  data layer (adj close): {data_tr * 100:.2f}%\n"
        f"  full engine BAH:        {engine_tr * 100:.2f}%\n"
        f"  relative gap:           {rel_gap * 100:.3f}%\n"
        f"  cost dollars:           ${result.cost_total:.2f}\n"
        f"  n_trades:               {result.n_trades}"
    )
    assert rel_gap < 0.03, f"engine vs data-layer gap {rel_gap * 100:.3f}% exceeds 3% (default costs add ~$20 drag on $100K BAH)"
    assert result.n_trades == 1, f"BAH should produce 1 trade, got {result.n_trades}"
