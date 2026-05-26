"""Market data fetching. yfinance for history; cached to parquet on disk."""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import yfinance as yf

CACHE_DIR = Path(__file__).parent / "logs" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def get_history(ticker: str, start: str, end: str, force_refresh: bool = False) -> pd.DataFrame:
    """Daily OHLCV with adjusted close. Columns: open, high, low, close, volume."""
    cache_file = CACHE_DIR / f"{ticker}_{start}_{end}.parquet"
    if cache_file.exists() and not force_refresh:
        return pd.read_parquet(cache_file)

    df = yf.download(ticker, start=start, end=end, auto_adjust=True, progress=False)
    if df.empty:
        raise RuntimeError(f"No data for {ticker}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df.to_parquet(cache_file)
    return df


def get_vix(start: str, end: str) -> pd.Series:
    """VIX close series (yfinance ^VIX). Used as volatility filter."""
    df = get_history("^VIX", start, end)
    return df["close"].rename("vix")
