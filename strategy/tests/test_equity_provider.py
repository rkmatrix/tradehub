"""Tests for the snapshot-pinned equity provider.

The `live_yfinance` tests hit yfinance and require network. The non-live tests
use the on-disk snapshot machinery only and run offline.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from strategy_core.data.equity_provider import (
    EquityDataProvider,
    SnapshotHandle,
    backtest_mode,
)


@pytest.mark.smoke
def test_backtest_mode_blocks_live_fetch(tmp_cache: Path):
    provider = EquityDataProvider(cache_dir=tmp_cache)
    with backtest_mode():
        with pytest.raises(RuntimeError, match="Live data fetch attempted inside backtest_mode"):
            provider.fetch_and_snapshot(["SPY"], "2024-01-01", "2024-02-01")


def _make_fake_snapshot(cache_dir: Path, ticker: str = "FAKE") -> SnapshotHandle:
    idx = pd.bdate_range("2024-01-02", periods=5)
    df = pd.DataFrame(
        {
            "Open": [100.0, 101, 102, 103, 104],
            "High": [101.0, 102, 103, 104, 105],
            "Low": [99.0, 100, 101, 102, 103],
            "Close": [100.5, 101.5, 102.5, 103.5, 104.5],
            "Volume": [1000.0] * 5,
            "Dividends": [0.0] * 5,
            "Stock Splits": [0.0] * 5,
        },
        index=idx,
    )
    snapshot_dir = cache_dir / "fakefake12345678"
    snapshot_dir.mkdir(parents=True)
    df.to_parquet(snapshot_dir / f"{ticker}.parquet")
    from strategy_core.data.equity_provider import _sha256_file

    manifest = {
        "tickers": [ticker],
        "start": "2024-01-02",
        "end": "2024-01-08",
        "source": "yfinance",
        "interval": "1d",
        "auto_adjust": False,
        "file_sha256": {ticker: _sha256_file(snapshot_dir / f"{ticker}.parquet")},
        "created_at": "2024-01-01T00:00:00+00:00",
        "row_counts": {ticker: 5},
    }
    (snapshot_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return SnapshotHandle(snapshot_dir=snapshot_dir)


@pytest.mark.smoke
def test_snapshot_handle_read_and_verify(tmp_cache: Path):
    handle = _make_fake_snapshot(tmp_cache)
    handle.verify()
    assert handle.tickers() == ("FAKE",)
    bars = handle.get_bars("FAKE", adjusted=False)
    assert len(bars) == 5
    panel = handle.get_close_panel(adjusted=False)
    assert panel.shape == (5, 1)


@pytest.mark.smoke
def test_snapshot_verify_detects_tamper(tmp_cache: Path):
    handle = _make_fake_snapshot(tmp_cache)
    p = handle.snapshot_dir / "FAKE.parquet"
    # Mutate the parquet content (rewrite with different data)
    df = pd.read_parquet(p)
    df.iloc[0, 0] = 9999.0
    df.to_parquet(p)
    with pytest.raises(RuntimeError, match="sha256 mismatch"):
        handle.verify()


@pytest.mark.smoke
def test_unknown_ticker_raises(tmp_cache: Path):
    handle = _make_fake_snapshot(tmp_cache)
    with pytest.raises(KeyError):
        handle.get_bars("NOPE")


@pytest.mark.smoke
def test_load_snapshot_by_hash(tmp_cache: Path):
    handle = _make_fake_snapshot(tmp_cache)
    provider = EquityDataProvider(cache_dir=tmp_cache)
    loaded = provider.load_snapshot(handle.hash)
    assert loaded.tickers() == handle.tickers()


# ---- Live (network) tests ----


@pytest.mark.integration
def test_live_spy_snapshot_and_total_return(tmp_cache: Path):
    """Pull SPY for ~10 years and verify total return is plausible and snapshot is content-pinned."""
    provider = EquityDataProvider(cache_dir=tmp_cache)
    end = pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
    start = end - pd.DateOffset(years=10)
    handle = provider.fetch_and_snapshot(["SPY"], start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    handle.verify()

    bars_adj = handle.get_bars("SPY", adjusted=True)
    assert len(bars_adj) > 2400, f"expected >2400 trading days, got {len(bars_adj)}"
    tr = bars_adj["Close"].iloc[-1] / bars_adj["Close"].iloc[0] - 1.0
    # SPY 10-year total return historically lands in roughly +100% to +400%; widen for safety.
    assert 0.5 < tr < 10.0, f"SPY 10y total return implausible: {tr:.4f}"

    # Compare against yfinance auto_adjust=True directly
    import yfinance as yf

    truth = yf.Ticker("SPY").history(
        start=start.strftime("%Y-%m-%d"),
        end=end.strftime("%Y-%m-%d"),
        auto_adjust=True,
        interval="1d",
    )
    truth.index = pd.to_datetime(truth.index).tz_localize(None)
    truth_tr = truth["Close"].iloc[-1] / truth["Close"].iloc[0] - 1.0
    # Our adjustment math should match yfinance's within 0.5%.
    rel = abs(tr - truth_tr) / max(abs(truth_tr), 1e-6)
    assert rel < 0.005, (
        f"Our adjusted SPY total return ({tr:.4f}) diverges from yfinance auto_adjust ({truth_tr:.4f}) "
        f"by {rel * 100:.3f}% — threshold 0.5%"
    )

    # Snapshot determinism: refetching same params should return same hash (idempotent)
    handle2 = provider.fetch_and_snapshot(["SPY"], start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    assert handle2.hash == handle.hash
