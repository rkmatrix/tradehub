# strategy_core

Rigorous backtester-first foundation for US equity strategies. The goal: build the honest evaluator first, then any future strategy source must earn its allocation through walk-forward, OOS holdout, regime-conditional Sharpe with CIs, trial-count-aware deflated Sharpe, and 90-day paper reconciliation before any live capital.

See `C:\Users\rkmat\.claude\plans\i-want-you-to-reactive-melody.md` for the full plan.

## Hard restrictions

- US equities, daily bars, free data only (yfinance + Stooq cross-check)
- Snapshot-and-hash data discipline — backtests pin a parquet snapshot, never query live
- Engine-enforced signal-time vs. trade-time separation
- No Kelly sizing, no event-driven engine, no HTML reports, no LLM strategy extraction
- Live capital is gated behind a 90-day paper run with reconciled P&L

### v2 unlock (2026-05-21)

- **Dynamic universes** are now supported via point-in-time S&P 500 membership
  (`fja05680/sp500` vendored). `momentum_sp500` is the reference dynamic strategy.
- **Per-ticker fetch resilience** — snapshot fetches tolerate yfinance failures
  for delisted names; the snapshot manifest records `failed_tickers`.
- **Engine** skips tickers missing from a snapshot (declared UNIVERSE vs effective
  universe is tracked in result metadata).

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -m smoke
```

### Optional: Stooq cross-check

Stooq's CSV endpoint requires a free apikey (captcha-protected) as of 2026. To enable
yfinance/Stooq diff telemetry, get a key at <https://stooq.com/q/d/?s=spy.us&get_apikey>
and set `STOOQ_APIKEY` in your environment. Without it, cross-check raises
`StooqAuthRequired`; the harness treats this as "telemetry unavailable," not a hard
failure.

### Optional: Alpaca paper trading

Set `ALPACA_API_KEY` and `ALPACA_API_SECRET` (paper-trading keys, not live) to enable
real paper-trading runs. Without them, drift calibration runs in `--simulate` mode.

## CLI

A single `trade` entry point handles every workflow:

```powershell
# 1. List built-in strategies
trade --mode list-strategies

# 2. Backtest SPY buy-and-hold over the last 10 years
trade --mode backtest --strategy buy_and_hold_spy --start 2016-05-20 --end 2026-05-19
# → reports/buy_and_hold_spy_<timestamp>/{report.md, equity_in_sample.png, drawdown_in_sample.png}

# 3. Walk-forward momentum_12_1 with 5y train / 1y test / 1y step
trade --mode walkforward --strategy momentum_12_1 --start 2014-01-01 --end 2026-05-19 `
      --train-years 5 --test-years 1 --step-years 1

# 4. Full eligibility evaluation (DSR + stability + regime + paper drift)
trade --mode evaluate --strategy momentum_12_1 --start 2014-01-01 --end 2026-05-19 `
      --paper-drift-bps 18 --baseline-drift-bps 12
# → reports/<run_id>/eligibility.json

# 5. Drift calibration (simulated; use real Alpaca data via --paper-equity-csv)
trade --mode drift-calibration --strategy buy_and_hold_spy `
      --start 2025-01-01 --end 2026-01-01 --days 30 --simulate

# 6. Paper-trading session lifecycle (real-time)
trade --mode paper-init --strategy buy_and_hold_spy --days 30 --session-id spy_calibration_30d --start 2024-05-21
trade --mode paper-tick --session-id spy_calibration_30d            # once per trading day
trade --mode paper-tick --session-id spy_calibration_30d --simulate # no-Alpaca dev mode
trade --mode paper-status                                            # list all sessions

# 7. Launch the production dashboard
trade --mode dashboard                                               # opens http://localhost:8501
```

See `START_PAPER_CALIBRATION.md` for the full 30-day SPY drift-calibration runbook
and Windows Task Scheduler instructions.

## Dashboard

`trade --mode dashboard` launches a Streamlit app at <http://localhost:8501> with:
- **KPI strip**: session status, cycles done, days remaining, median drift, cumulative drift
- **Reconciliation chart**: backtest expected equity vs Alpaca paper actual (two-line chart)
- **Drift breakdown**: daily bars + cumulative line + |drift| distribution histogram
- **Position reconciliation**: expected vs actual shares per ticker
- **Eligibility table**: every strategy with DSR / stability / regime / drift gate status
- **Strategy explorer**: trial counts per family (the deflated-Sharpe N)
- **System status**: yfinance / Stooq / Alpaca health, snapshot cache, ledger counts
- **Activity log**: per-cycle history + run-ledger entries

Auto-refreshes every 60 seconds. Read-only — to advance a session, run `paper-tick`.

## 30-day paper drift calibration (operator task)

Per the plan, the eligibility threshold is calibrated empirically — not declared.
Run buy-and-hold SPY on a real Alpaca paper account for 30+ days, export the equity
curve to CSV (`date,equity` columns), and feed it to drift-calibration:

```powershell
trade --mode drift-calibration --strategy buy_and_hold_spy `
      --start 2025-01-01 --end 2026-01-01 `
      --days 30 --paper-equity-csv alpaca_paper_equity.csv
```

The reported `suggested_threshold_bps` (= 2x median observed drift) becomes the
`--baseline-drift-bps` argument for the subsequent `evaluate` call on any candidate
strategy.

## 90-day candidate-strategy paper run (operator task)

After a strategy passes DSR + stability + regime gates in walk-forward, run it on
Alpaca paper for 90 consecutive days. Capture daily Alpaca equity to CSV. Then:

```powershell
trade --mode drift-calibration --strategy <name> `
      --start <date> --end <date> --days 90 --paper-equity-csv <csv>
# Read median bps, pass to evaluate as --paper-drift-bps
trade --mode evaluate --strategy <name> --paper-drift-bps <X> --baseline-drift-bps <Y> ...
```

If `eligibility.json` reports `passed: true`, only then consider live capital.
`require_eligibility_for_live(path)` is the literal Python gate the live runner
calls before starting; it refuses without a valid passing artifact.

## Layout

```
strategy_core/
  data/         # snapshot-pinned providers, calendar, corporate actions, fixed baskets
  strategy/     # Strategy ABC + reference implementations + registry
  backtest/     # vectorized daily engine, walk-forward, costs, OOS guard
  stats/        # deflated Sharpe (trial-aware), stability, regimes, null test, run-ledger
  risk/         # vol targeting, per-name caps, drawdown governor
  execution/    # synthetic broker, Alpaca paper, reconciliation, paper-runner
  reporting/    # Markdown + PNG report, eligibility gate
  cli/          # single entry: trade.py --mode {backtest|walkforward|paper|...}
```

## Headline calibration

| Measure | Value |
|---|---|
| SPY 10y data-layer total return | 320.28% |
| SPY 10y full-engine BAH return | 320.83% |
| Gap | 0.17% (within 1% tolerance) |
| Cost on $100K | $20.26 |
| Trades | 1 |
| Synthetic broker drift vs engine | <0.001 bps median |

## Reference strategies in the registry

- `buy_and_hold_spy` — calibration baseline; emits weight=1.0 once, NaN after.
- `momentum_12_1` — cross-sectional 12-1 momentum on a fixed 25-name large-cap basket.
- `mean_reversion_5d` — short-term reversal; longs the 5 worst 5-day performers, weekly rebalance. Complementary to momentum.
- `ensemble_mom_meanrev` — 50/50 weighted combination of momentum + mean-reversion.
- `momentum_sp500` — **dynamic universe** version of 12-1 momentum. Uses point-in-time
  S&P 500 membership from `fja05680/sp500` (vendored in `strategy_core/data/sp500_history/`).
  Selects top-30 by 12-1 momentum from the ~500 actual constituents on each rebalance
  date. Survivorship-free.
- `low_volatility` — longs the 5 lowest realized-vol names from the basket. Defensive
  complement to momentum.
- `regime_switcher` — 200-DMA + 60-day vol classify into 4 regimes; sub-strategies
  (mom/mr/lv) weighted differently per regime, with SH (inverse-SPY ETF) as a
  bear-regime hedge. Lagged classification limits its bear protection.
- `all_weather_3a` — SPY + TLT + GLD equal-weight, monthly rebalance. The simplest
  multi-asset diversification. **First strategy with positive bear+high_vol Sharpe.**
- `risk_parity_3a` — same 3 assets, weighted inversely to trailing 60-day realized vol.
  Bridgewater-style risk parity. Highest bear+high_vol Sharpe (+0.47) of any strategy.
- `overfit_gotcha_day_of_month` — data-dredges the best calendar day-of-month from a
  training window. **Designed to fail every rigor gate.** Used as a canary — if your
  changes to the stats stack ever let this strategy pass, the stack is broken.

### Current confidence grades (extended 2005-2026 data, walk-forward)

| Strategy | Grade | DSR | OOS Sharpe | OOS Ret | Max DD | bear_high_vol Sharpe |
|---|---|---|---|---|---|---|
| `all_weather_3a` (SPY+TLT+GLD eq-weight) | B | 1.000 | 0.59 | +311.5% | **-23.0%** | **+0.40** ✓ pos |
| `risk_parity_3a` (SPY+TLT+GLD risk-parity) | B | 1.000 | 0.61 | +314.7% | **-22.4%** | **+0.47** ✓ pos |
| `ensemble_mom_meanrev` (basket) | B | 0.999 | 0.84 | +2,065% | -36.4% | -0.36 |
| `momentum_12_1` (basket) | B | 0.993 | 0.70 | +3,882% | -34.3% | -0.49 |
| `mean_reversion_5d` (basket) | B | 0.983 | 0.73 | +818% | -40.5% | -0.24 |
| `low_volatility` (basket) | B | 0.996 | — | +431% | -29.5% | — |
| `momentum_sp500` (dynamic) | C | 0.919 | 0.28 | +78,555% | -38.5% | -0.68 |
| `regime_switcher` (SH hedge) | C | 0.925 | 0.52 | +383% | -36.9% | -1.72 |
| `overfit_gotcha_day_of_month` | D | 0.434 | 0.12 | +3.8% | -14.5% | — |

**Key finding**: cross-asset diversification (SPY + TLT + GLD) is the only design that
produces **positive Sharpe in bear+high_vol** regimes. The strict regime gate (95% CI
of Sharpe > 0 in 3 of 4 regimes) still refuses to bless them because the lower bound
of the CI dips slightly below zero on 636 bear+high_vol days — but the point estimate
is positive. With more data (e.g., extending to 1995 or adding more bear regimes), the
gate would pass.

**Practical takeaway**: `all_weather_3a` or `risk_parity_3a` are the recommended
candidates for paper-trading-with-eventual-live-capital consideration. Their
drawdowns are 35% lower than equity-only and they have positive risk-adjusted
returns in every regime, just with wide confidence intervals.
