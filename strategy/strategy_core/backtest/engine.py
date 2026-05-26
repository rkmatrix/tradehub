"""Vectorized daily backtest engine.

**Signal-time vs trade-time separation** is enforced by the engine, not by convention:
  - The strategy returns target weights at row T (computed from data <= T).
  - The engine **shifts** these targets forward by one bar before trading, so weights
    decided at close of T are executed at the *next* bar's reference price (default:
    next day's close, which is the cleanest free-data choice; open prices have higher
    spread and worse fill realism).
  - As a result, even a strategy that internally peeks at future prices cannot fill
    on the same bar as the look-ahead — the worst it can do is be a 1-bar perfect
    predictor, which the validation suite will catch.

NaN-as-hold semantics:
  - If the (shifted) target weight for a ticker is NaN on day T, the engine **does
    nothing** — the position drifts with price.
  - If the target is a number, the engine rebalances that ticker to the target weight
    (subject to ADV cap), paying costs.

Output:
  - equity_curve: pd.Series indexed by trading day, in dollars
  - trades: pd.DataFrame of every executed trade
  - positions: pd.DataFrame of EOD shares held per ticker
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..data.equity_provider import SnapshotHandle, backtest_mode
from ..strategy.base import Strategy
from .costs import CostModel


@dataclass
class BacktestResult:
    equity_curve: pd.Series
    trades: pd.DataFrame
    positions: pd.DataFrame
    cash: pd.Series
    cost_total: float
    n_trades: int
    metadata: dict = field(default_factory=dict)

    def total_return(self) -> float:
        return float(self.equity_curve.iloc[-1] / self.equity_curve.iloc[0] - 1.0)


@dataclass
class EngineConfig:
    initial_capital: float = 100_000.0
    cost_model: CostModel = field(default_factory=CostModel)
    rebalance_tolerance: float = 5e-4  # don't trade if |target_weight - current_weight| < this
    adv_lookback: int = 20
    execution_price: str = "Close"  # one of {"Open", "Close"} — column used as the trade price


def run_backtest(
    strategy: Strategy,
    snapshot: SnapshotHandle,
    *,
    config: EngineConfig | None = None,
    start: pd.Timestamp | str | None = None,
    end: pd.Timestamp | str | None = None,
) -> BacktestResult:
    """Run a daily-bar backtest of `strategy` against `snapshot`.

    Enforces:
      - backtest_mode() lock during the entire run (live fetches blocked)
      - signal/trade-time separation via 1-bar shift of strategy weights
      - ADV cap on every trade
    """
    cfg = config or EngineConfig()
    universe = strategy.UNIVERSE

    with backtest_mode():
        # 1. Gather adjusted close + unadjusted volume panels for sizing & cost model.
        # Tolerate tickers missing from the snapshot (e.g., delisted names that yfinance
        # couldn't fetch). They simply won't be tradable in this backtest.
        snap_tickers = set(snapshot.tickers())
        close_cols: dict[str, pd.Series] = {}
        vol_cols: dict[str, pd.Series] = {}
        missing_in_snapshot: list[str] = []
        for t in universe:
            if t not in snap_tickers:
                missing_in_snapshot.append(t)
                continue
            try:
                adj = snapshot.get_bars(t, adjusted=True)
                unadj = snapshot.get_bars(t, adjusted=False)
            except KeyError:
                missing_in_snapshot.append(t)
                continue
            close_cols[t] = adj[cfg.execution_price]
            vol_cols[t] = unadj["Volume"]
        if not close_cols:
            raise RuntimeError(
                f"None of the {len(universe)} universe tickers are in snapshot {snapshot.hash}. "
                f"Snapshot universe: {len(snap_tickers)} tickers."
            )
        prices = pd.DataFrame(close_cols).sort_index()
        volumes = pd.DataFrame(vol_cols).sort_index().reindex(prices.index).fillna(0.0)

        # Optionally truncate the run window
        if start is not None:
            prices = prices.loc[pd.Timestamp(start):]
            volumes = volumes.loc[pd.Timestamp(start):]
        if end is not None:
            prices = prices.loc[:pd.Timestamp(end)]
            volumes = volumes.loc[:pd.Timestamp(end)]

        if prices.empty:
            raise ValueError("No price data in the requested window")
        if len(prices) <= strategy.required_lookback():
            raise ValueError(
                f"Not enough bars ({len(prices)}) for lookback {strategy.required_lookback()}"
            )

        # 2. Generate signals (strategy sees full series but contract says weight at T
        #    only uses data <= T). Engine then shifts by 1 bar to enforce next-bar exec.
        # Effective universe = tickers actually available in this snapshot (subset of declared UNIVERSE).
        effective_universe = tuple(close_cols.keys())
        raw_signals = strategy.generate_signals(prices)
        if not isinstance(raw_signals, pd.DataFrame):
            raise TypeError("strategy.generate_signals must return a DataFrame")
        # Align to the price panel and to effective universe (missing tickers can't be traded)
        signals = raw_signals.reindex(index=prices.index, columns=list(effective_universe))
        # Shift: weight decided at close of T executes at next bar (T+1).
        # First bar has no prior signal, so no trades on day 0 — first trade is on day 1.
        signals_to_execute = signals.shift(1)

        # 3. Trailing ADV in dollars
        adv_shares = volumes.rolling(cfg.adv_lookback, min_periods=1).mean()
        adv_notional = adv_shares * prices

        # 4. Walk forward
        n = len(prices)
        cash = cfg.initial_capital
        holdings = pd.Series(0.0, index=list(effective_universe))
        equity_log = np.zeros(n)
        cash_log = np.zeros(n)
        positions_log = np.zeros((n, len(effective_universe)))
        trade_rows: list[dict] = []
        cost_total = 0.0
        n_trades = 0

        for i, date in enumerate(prices.index):
            px = prices.iloc[i]
            equity_before_trades = float(cash + (holdings * px).sum())

            tgt = signals_to_execute.iloc[i]  # Series with NaN-as-hold semantics

            # Determine which tickers to trade
            for j, t in enumerate(effective_universe):
                target_w = tgt[t]
                if pd.isna(target_w):
                    continue
                if pd.isna(px[t]):
                    continue
                price_t = float(px[t])
                if price_t <= 0:
                    continue
                current_value = float(holdings[t]) * price_t
                current_w = current_value / equity_before_trades if equity_before_trades > 0 else 0.0
                if abs(target_w - current_w) < cfg.rebalance_tolerance:
                    continue
                target_value = target_w * equity_before_trades
                trade_value = target_value - current_value
                signed_shares = trade_value / price_t
                capped_shares, cost = cfg.cost_model.trade_cost(
                    signed_shares=signed_shares,
                    price=price_t,
                    adv_notional=float(adv_notional.iloc[i][t]),
                )
                if capped_shares == 0:
                    continue
                cash -= capped_shares * price_t  # buy: cash down; sell: cash up
                cash -= cost
                holdings[t] = float(holdings[t]) + capped_shares
                cost_total += cost
                n_trades += 1
                trade_rows.append(
                    {
                        "date": date,
                        "ticker": t,
                        "shares": capped_shares,
                        "price": price_t,
                        "notional": capped_shares * price_t,
                        "cost": cost,
                        "target_w": target_w,
                        "prev_w": current_w,
                    }
                )

            # Mark to market at end of day
            mtm = 0.0
            for t in effective_universe:
                if pd.notna(px[t]):
                    mtm += float(holdings[t]) * float(px[t])
            equity_log[i] = float(cash + mtm)
            cash_log[i] = cash
            for j, t in enumerate(effective_universe):
                positions_log[i, j] = float(holdings[t])

        equity_curve = pd.Series(equity_log, index=prices.index, name="equity")
        cash_series = pd.Series(cash_log, index=prices.index, name="cash")
        positions = pd.DataFrame(positions_log, index=prices.index, columns=list(effective_universe))
        trades = pd.DataFrame(trade_rows)
        if not trades.empty:
            trades = trades.set_index("date")

        return BacktestResult(
            equity_curve=equity_curve,
            trades=trades,
            positions=positions,
            cash=cash_series,
            cost_total=cost_total,
            n_trades=n_trades,
            metadata={
                "strategy": strategy.metadata(),
                "snapshot_hash": snapshot.hash,
                "initial_capital": cfg.initial_capital,
                "execution_price": cfg.execution_price,
                "declared_universe_size": len(universe),
                "effective_universe_size": len(effective_universe),
                "missing_from_snapshot": len(missing_in_snapshot),
            },
        )
