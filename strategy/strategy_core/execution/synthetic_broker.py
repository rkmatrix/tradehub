"""Synthetic broker — replays a backtest's trade log into an independent accounting state.

Purpose: prove the accounting math BEFORE Alpaca's quirks (paper fills, MOC behavior,
NBBO simulation) enter the picture. If a backtest produces a trade log and the
synthetic broker, fed that exact log, produces a divergent equity curve, the bug is
in the engine or the synthetic — not in the broker integration. Fix it here first.

In Phase 5, we swap this for the Alpaca paper broker. The reconciliation harness
(execution/reconciliation.py) compares the two equity curves day-by-day.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import pandas as pd


@dataclass
class SyntheticBroker:
    """Replays a trade log + price panel into an EOD equity curve.

    Trade log columns (any DataFrame with these is accepted):
      - ticker (str)
      - shares (signed: + buy, - sell)
      - price (float)
      - cost (float, positive dollars)
    Index: date (one trade per row; multiple trades per date allowed).
    """

    initial_capital: float
    universe: tuple[str, ...]
    _cash: float = field(init=False)
    _holdings: dict[str, float] = field(init=False)

    def __post_init__(self):
        self._cash = self.initial_capital
        self._holdings = dict.fromkeys(self.universe, 0.0)

    def replay(self, trades: pd.DataFrame, price_panel: pd.DataFrame) -> pd.Series:
        """Replay `trades` against `price_panel` and return an EOD equity Series."""
        if not price_panel.index.is_monotonic_increasing:
            raise ValueError("price_panel index must be sorted")
        if trades.empty:
            return self._mark_series(price_panel)

        # Ensure trade index aligns to dates in the price panel
        trades = trades.copy()
        trades.index = pd.to_datetime(trades.index)

        equity = []
        trade_iter = trades.groupby(trades.index)
        trades_by_date: dict[pd.Timestamp, pd.DataFrame] = dict(trade_iter.__iter__())

        for date in price_panel.index:
            if date in trades_by_date:
                day_trades = trades_by_date[date]
                for _, row in day_trades.iterrows():
                    t = row["ticker"]
                    if t not in self._holdings:
                        raise KeyError(f"Trade in ticker {t!r} not in broker universe {self.universe}")
                    self._cash -= row["shares"] * row["price"]
                    self._cash -= row["cost"]
                    self._holdings[t] = self._holdings[t] + row["shares"]
            px = price_panel.loc[date]
            mark = self._cash + sum(self._holdings[t] * float(px[t]) for t in self.universe)
            equity.append(mark)

        return pd.Series(equity, index=price_panel.index, name="synthetic_equity")

    def _mark_series(self, price_panel: pd.DataFrame) -> pd.Series:
        # No trades: equity = initial cash for all days
        return pd.Series(self.initial_capital, index=price_panel.index, name="synthetic_equity")

    @property
    def cash(self) -> float:
        return self._cash

    @property
    def holdings(self) -> Mapping[str, float]:
        return dict(self._holdings)
