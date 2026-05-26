"""Agent 1: The Wheel (synthetic backtest).

Real option price history is not free / not in yfinance. We approximate by:
  1. Estimating implied vol from realized vol with a small risk premium (IV ~ 1.10 * RV30).
  2. Pricing weekly options with Black-Scholes.
  3. Picking the 30-delta strike each Friday.
  4. Holding to next Friday; settling intrinsic value.

This is a SYNTHETIC backtest. Real-world differences:
  - IV is not exactly 1.10*RV (vol risk premium varies).
  - Bid/ask spreads on options are wider than stocks (we apply 1% premium haircut).
  - Early assignment and dividend risk on CCs (ignored).
  - Actual market makers will not always fill at mid (we use mid - haircut).

Strategy:
  - Friday close: if flat, sell 1-week 30-delta cash-secured put.
  - Next Friday close: if S < K, assigned at K (now long shares); else expire, collect premium.
  - If long shares: sell 1-week 30-delta covered call; if S >= K, called away.

Position size: 1 contract (100 shares) per backtest unit; equity = cash + share value.
We normalize by starting cash for cross-strategy comparison.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from backtest import BacktestResult, compute_stats
from config import BacktestConfig, RISK_FREE_RATE
from data import get_history


SQRT_252 = np.sqrt(252.0)


def realized_vol(close: pd.Series, window: int = 30) -> pd.Series:
    log_ret = np.log(close / close.shift(1))
    return log_ret.rolling(window).std() * SQRT_252


def bs_put_price(S: float, K: float, T: float, sigma: float, r: float) -> float:
    if T <= 0 or sigma <= 0:
        return max(K - S, 0.0)
    d1 = (np.log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    return K * np.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)


def bs_call_price(S: float, K: float, T: float, sigma: float, r: float) -> float:
    if T <= 0 or sigma <= 0:
        return max(S - K, 0.0)
    d1 = (np.log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    return S * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)


def strike_for_put_delta(S: float, T: float, sigma: float, r: float, target_delta: float = 0.30) -> float:
    """30-delta put: |delta| = 0.30 => N(-d1) = 0.30 => d1 = -norm.ppf(0.30) = +0.5244."""
    d1 = -norm.ppf(target_delta)
    return S * np.exp(-(d1 * sigma * np.sqrt(T) - (r + sigma * sigma / 2) * T))


def strike_for_call_delta(S: float, T: float, sigma: float, r: float, target_delta: float = 0.30) -> float:
    """30-delta call: delta = N(d1) = 0.30 => d1 = norm.ppf(0.30) = -0.5244."""
    d1 = norm.ppf(target_delta)
    return S * np.exp(-(d1 * sigma * np.sqrt(T) - (r + sigma * sigma / 2) * T))


def run_wheel(
    ticker: str = "SPY",
    cfg: BacktestConfig = BacktestConfig(),
    iv_premium: float = 1.10,        # IV ~ 1.10 * realized vol
    target_delta: float = 0.30,
    spread_haircut: float = 0.01,    # 1% of premium lost to bid/ask
) -> BacktestResult:
    px = get_history(ticker, cfg.start, cfg.end)
    rv = realized_vol(px["close"], 30)

    # Use Fridays only (weekly expiry approximation)
    fridays = px.index[px.index.weekday == 4]
    r = RISK_FREE_RATE
    T = 7 / 365.0

    cash = cfg.starting_cash
    shares = 0
    share_cost_basis = 0.0
    equity_records = []
    trades_list = []
    contract_size = 100

    # We size: 1 contract requires K * 100 collateral. Start with whatever capital can cover.
    for i, fri in enumerate(fridays[:-1]):
        next_fri = fridays[i + 1]
        S = px.loc[fri, "close"]
        sigma_realized = rv.loc[fri]
        if pd.isna(sigma_realized) or sigma_realized <= 0:
            equity_records.append((fri, cash + shares * S))
            continue
        sigma = sigma_realized * iv_premium
        S_next = px.loc[next_fri, "close"]

        if shares == 0:
            # Sell cash-secured put
            K = strike_for_put_delta(S, T, sigma, r, target_delta)
            K = round(K)  # SPY strikes are integer dollars
            collateral = K * contract_size
            if cash < collateral:
                equity_records.append((fri, cash + shares * S))
                continue
            prem = bs_put_price(S, K, T, sigma, r) * (1 - spread_haircut) * contract_size
            cash += prem
            if S_next < K:
                # Assigned
                cash -= K * contract_size
                shares = contract_size
                share_cost_basis = K - prem / contract_size
                trades_list.append({
                    "entry_date": fri, "exit_date": next_fri,
                    "type": "CSP_assigned", "pnl_pct": (prem - (K - S_next) * contract_size) / cfg.starting_cash,
                })
            else:
                trades_list.append({
                    "entry_date": fri, "exit_date": next_fri,
                    "type": "CSP_expired", "pnl_pct": prem / cfg.starting_cash,
                })
        else:
            # Sell covered call
            K = strike_for_call_delta(S, T, sigma, r, target_delta)
            K = round(K)
            prem = bs_call_price(S, K, T, sigma, r) * (1 - spread_haircut) * contract_size
            cash += prem
            if S_next > K:
                # Called away
                cash += K * contract_size
                stock_pnl = (K - share_cost_basis) * contract_size
                shares = 0
                share_cost_basis = 0.0
                trades_list.append({
                    "entry_date": fri, "exit_date": next_fri,
                    "type": "CC_called", "pnl_pct": (prem + stock_pnl) / cfg.starting_cash,
                })
            else:
                trades_list.append({
                    "entry_date": fri, "exit_date": next_fri,
                    "type": "CC_expired", "pnl_pct": prem / cfg.starting_cash,
                })

        equity_records.append((next_fri, cash + shares * S_next))

    eq_df = pd.DataFrame(equity_records, columns=["date", "equity"]).set_index("date")
    equity = eq_df["equity"].reindex(px.index, method="ffill").fillna(cfg.starting_cash)
    trades = pd.DataFrame(trades_list)
    exposure = 1.0  # always either in cash-secured put or covered call
    stats = compute_stats(equity, trades, exposure)
    return BacktestResult(
        name=f"Wheel [{ticker}] (30d, IV={iv_premium:.2f}*RV, weekly)",
        equity=equity,
        trades=trades,
        stats=stats,
    )


if __name__ == "__main__":
    result = run_wheel("SPY")
    print(result.summary())
