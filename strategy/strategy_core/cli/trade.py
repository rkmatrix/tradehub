"""Single CLI entry point for strategy_core.

Usage::

  trade --mode list-strategies
  trade --mode snapshot --tickers SPY,AAPL --start 2015-01-01 --end 2025-01-01
  trade --mode backtest --strategy buy_and_hold_spy --start 2015-01-01 --end 2025-01-01
  trade --mode walkforward --strategy momentum_12_1 --train-years 5 --test-years 1
  trade --mode drift-calibration --days 30 [--simulate]   # --simulate for no-Alpaca dev
  trade --mode evaluate --strategy momentum_12_1 [--paper-drift-bps 18 --baseline-drift-bps 12]
  trade --mode report --strategy momentum_12_1
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

# Load .env BEFORE any module that reads env vars
try:
    from dotenv import load_dotenv

    _env_path = Path.cwd() / ".env"
    if _env_path.exists():
        load_dotenv(_env_path, override=False)
except ImportError:
    pass

from ..backtest.costs import CostModel
from ..backtest.engine import EngineConfig, run_backtest
from ..backtest.walkforward import WalkForwardConfig, run_walkforward
from ..data.equity_provider import EquityDataProvider
from ..data.synthetic import build_extended_snapshot, EXTENDED_START
from ..execution.alpaca_paper import AlpacaConfig, AlpacaPaperBroker
from ..execution.paper_runner import (
    DEFAULT_SESSION_DIR,
    PaperSession,
    calibrate_drift_from_curves,
    init_session,
    list_sessions,
    run_paper_cycle,
    simulate_drift_calibration,
)
from ..reporting.eligibility import (
    evaluate_eligibility,
    write_eligibility_artifact,
)
from ..reporting.report import ReportInput, generate_report
from ..stats.run_ledger import RunLedger
from ..stats.stability import parameter_stability
from ..strategy.registry import get_strategy, list_strategies


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--strategy", help="Strategy name from registry")
    p.add_argument("--start", help="Start date YYYY-MM-DD")
    p.add_argument("--end", help="End date YYYY-MM-DD")
    p.add_argument("--snapshot-hash", help="Use an existing snapshot by hash instead of fetching")
    p.add_argument("--cache-dir", default=".cache/snapshots")
    p.add_argument("--initial-capital", type=float, default=100_000.0)
    p.add_argument("--reports-dir", default="reports")
    p.add_argument("--ledger-path", default="run_ledger.jsonl")


def _load_or_fetch_snapshot(args, tickers: list[str]):
    provider = EquityDataProvider(cache_dir=args.cache_dir)
    if args.snapshot_hash:
        return provider.load_snapshot(args.snapshot_hash)
    if not args.start or not args.end:
        raise SystemExit("--start and --end are required when --snapshot-hash is not supplied")
    # Always tolerate per-ticker failures — for dynamic universes with delisted names,
    # ~30% will fail on yfinance and that's expected. Manifest records the failures.
    return provider.fetch_and_snapshot(
        tickers, args.start, args.end,
        allow_failures=True, min_success_count=max(1, len(tickers) // 3),
    )


def _run_id(strategy_name: str) -> str:
    from datetime import datetime, timezone
    return f"{strategy_name}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"


def cmd_list_strategies(args) -> int:
    for s in list_strategies():
        print(s)
    return 0


def cmd_snapshot(args) -> int:
    if not args.tickers:
        raise SystemExit("--tickers is required for snapshot mode")
    tickers = [t.strip().upper() for t in args.tickers.split(",")]
    snap = _load_or_fetch_snapshot(args, tickers)
    print(json.dumps({"hash": snap.hash, "tickers": list(snap.tickers()), "dir": str(snap.snapshot_dir)}, indent=2))
    return 0


def cmd_backtest(args) -> int:
    strat_cls = get_strategy(args.strategy)
    strategy = strat_cls()
    snap = _load_or_fetch_snapshot(args, list(strategy.UNIVERSE))
    cfg = EngineConfig(initial_capital=args.initial_capital, cost_model=CostModel())
    result = run_backtest(strategy, snap, config=cfg)
    ledger = RunLedger(args.ledger_path)
    ledger.append(
        ledger.make_entry(
            strategy_metadata=strategy.metadata(),
            family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
            snapshot_hash=snap.hash,
            mode="backtest",
        )
    )
    out_dir = Path(args.reports_dir) / _run_id(strategy.name)
    inp = ReportInput(
        strategy_name=strategy.name,
        family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
        snapshot_hash=snap.hash,
        in_sample_result=result,
        ledger=ledger,
    )
    md = generate_report(inp, out_dir)
    print(f"Report: {md}")
    print(f"  Total return: {result.total_return()*100:.2f}%")
    print(f"  N trades:     {result.n_trades}")
    print(f"  Costs:        ${result.cost_total:.2f}")
    return 0


def cmd_walkforward(args) -> int:
    strat_cls = get_strategy(args.strategy)
    strategy = strat_cls()
    snap = _load_or_fetch_snapshot(args, list(strategy.UNIVERSE))
    cfg = WalkForwardConfig(
        train_years=args.train_years,
        test_years=args.test_years,
        step_years=args.step_years,
        engine_config=EngineConfig(initial_capital=args.initial_capital),
    )
    ledger = RunLedger(args.ledger_path)
    sweep_id = _run_id(strategy.name)
    wf = run_walkforward(strat_cls, snap, config=cfg, ledger=ledger, sweep_id=sweep_id)

    spy_close = None
    try:
        # If SPY is in universe, use it directly; otherwise pull SPY from same cache
        if "SPY" in strategy.UNIVERSE:
            spy_close = snap.get_bars("SPY", adjusted=True)["Close"]
        else:
            provider = EquityDataProvider(cache_dir=args.cache_dir)
            spy_snap = provider.fetch_and_snapshot(
                ["SPY"],
                str(snap.date_range()[0].date()),
                str(snap.date_range()[1].date()),
            )
            spy_close = spy_snap.get_bars("SPY", adjusted=True)["Close"]
    except Exception as e:  # noqa: BLE001
        print(f"WARN: could not fetch SPY for regime classification: {e}", file=sys.stderr)

    out_dir = Path(args.reports_dir) / sweep_id
    inp = ReportInput(
        strategy_name=strategy.name,
        family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
        snapshot_hash=snap.hash,
        walkforward_result=wf,
        spy_close=spy_close,
        ledger=ledger,
    )
    md = generate_report(inp, out_dir)
    print(f"Report: {md}")
    print(f"  Folds: {wf.metadata['n_folds']}")
    if len(wf.stitched_equity) > 1:
        tr = float(wf.stitched_equity.iloc[-1] / wf.stitched_equity.iloc[0] - 1)
        print(f"  Stitched OOS total return: {tr*100:.2f}%")
    return 0


def cmd_drift_calibration(args) -> int:
    strat_cls = get_strategy(args.strategy or "buy_and_hold_spy")
    strategy = strat_cls()
    snap = _load_or_fetch_snapshot(args, list(strategy.UNIVERSE))
    cfg = EngineConfig(initial_capital=args.initial_capital)
    result = run_backtest(strategy, snap, config=cfg)
    # Restrict to the last `--days` trading days
    expected = result.equity_curve.iloc[-args.days:] if len(result.equity_curve) > args.days else result.equity_curve

    if args.simulate:
        paper = simulate_drift_calibration(expected, drift_bps_per_day=args.simulated_drift_bps, seed=args.seed)
    else:
        # Real Alpaca paper drift would be measured from an actual paper account.
        # For now we require the user to run the paper daemon for `--days` days and supply
        # the actual equity curve via --paper-equity-csv.
        if not args.paper_equity_csv:
            raise SystemExit(
                "Real drift calibration requires --paper-equity-csv pointing to a CSV with date,equity columns "
                "captured from the Alpaca paper account over the calibration period. "
                "Or use --simulate for dev/CI purposes."
            )
        paper = pd.read_csv(args.paper_equity_csv, parse_dates=["date"]).set_index("date")["equity"]
    calib = calibrate_drift_from_curves(expected, paper)
    print(calib.summary())
    out = {
        "median_abs_bps": calib.median_abs_bps,
        "p95_abs_bps": calib.p95_abs_bps,
        "max_abs_bps": calib.max_abs_bps,
        "n_days": calib.n_days,
        "suggested_threshold_bps": calib.suggested_threshold_bps,
        "snapshot_hash": snap.hash,
        "simulated": args.simulate,
    }
    out_path = Path(args.reports_dir) / f"drift_calibration_{snap.hash}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nSaved: {out_path}")
    return 0


def _ctor_param_names(strat_cls) -> set[str]:
    sig = inspect.signature(strat_cls.__init__)
    return {n for n in sig.parameters if n != "self"}


def _ctor_param_types(strat_cls) -> dict[str, type]:
    sig = inspect.signature(strat_cls.__init__)
    types: dict[str, type] = {}
    for name, p in sig.parameters.items():
        if name == "self":
            continue
        if p.default is not inspect.Parameter.empty:
            types[name] = type(p.default)
        elif p.annotation in (int, float, bool, str):
            types[name] = p.annotation
        else:
            types[name] = float
    return types


def _stability_run(strat_cls, snap, base_params: dict) -> "callable":
    """Build the run_with_params closure for parameter_stability.

    Filters perturbed params to those the constructor actually accepts, and
    coerces back to the constructor's expected type (int stays int).
    """
    accepted = _ctor_param_names(strat_cls)
    types = _ctor_param_types(strat_cls)

    def run_with_params(params):
        kwargs: dict[str, object] = {}
        for k, v in params.items():
            if k not in accepted:
                continue
            t = types.get(k, float)
            if t is int:
                kwargs[k] = int(round(v))
            elif t is float:
                kwargs[k] = float(v)
            else:
                kwargs[k] = v
        inst = strat_cls(**kwargs)
        result = run_backtest(inst, snap, config=EngineConfig())
        return result.equity_curve.pct_change().dropna()

    return run_with_params


def cmd_evaluate(args) -> int:
    strat_cls = get_strategy(args.strategy)
    strategy = strat_cls()
    snap = _load_or_fetch_snapshot(args, list(strategy.UNIVERSE))

    # Walk-forward as OOS proxy (we don't have a separate OOS holdout split here unless --oos-start)
    cfg = WalkForwardConfig(
        train_years=args.train_years,
        test_years=args.test_years,
        step_years=args.step_years,
        engine_config=EngineConfig(initial_capital=args.initial_capital),
    )
    ledger = RunLedger(args.ledger_path)
    sweep_id = _run_id(strategy.name)
    wf = run_walkforward(strat_cls, snap, config=cfg, ledger=ledger, sweep_id=sweep_id)
    oos_returns = wf.stitched_equity.pct_change().dropna()
    if len(oos_returns) < 30:
        print("ERROR: not enough OOS returns for evaluation", file=sys.stderr)
        return 2

    # SPY for regime (fetch separately if not in universe)
    spy_close = None
    try:
        if "SPY" in strategy.UNIVERSE:
            spy_close = snap.get_bars("SPY", adjusted=True)["Close"]
        else:
            provider = EquityDataProvider(cache_dir=args.cache_dir)
            d0, d1 = snap.date_range()
            spy_snap = provider.fetch_and_snapshot(["SPY"], str(d0.date()), str(d1.date()))
            spy_close = spy_snap.get_bars("SPY", adjusted=True)["Close"]
    except Exception as e:  # noqa: BLE001
        print(f"WARN: could not fetch SPY for regime classification: {e}", file=sys.stderr)

    # Parameter stability — only ctor params, only numeric, with proper types
    accepted = _ctor_param_names(strat_cls)
    base_params_full = strategy.metadata()
    base_params = {
        k: v for k, v in base_params_full.items()
        if k in accepted and isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    try:
        stab = parameter_stability(
            oos_returns,
            baseline_params=base_params,
            run_with_params=_stability_run(strat_cls, snap, base_params),
            perturb_pct=0.10,
        )
    except Exception as e:  # noqa: BLE001
        print(f"WARN: stability test errored: {e}", file=sys.stderr)
        stab = None

    # Build plain-English training-data summary for the artifact
    snap_d0, snap_d1 = snap.date_range()
    bars_count = len(snap.get_close_panel().index) if snap else 0
    training_data = {
        "tickers": list(strategy.UNIVERSE),
        "n_tickers": len(strategy.UNIVERSE),
        "start_date": str(snap_d0.date()),
        "end_date": str(snap_d1.date()),
        "n_trading_days": bars_count,
        "total_years": round((snap_d1 - snap_d0).days / 365.25, 2),
        "snapshot_hash": snap.hash,
        "data_source": "yfinance",
        "walkforward_train_years": args.train_years,
        "walkforward_test_years": args.test_years,
        "walkforward_step_years": args.step_years,
        "walkforward_n_folds": wf.metadata["n_folds"],
    }

    result = evaluate_eligibility(
        strategy_name=strategy.name,
        family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
        oos_returns=oos_returns,
        spy_close=spy_close,
        stability=stab,
        paper_drift_bps=args.paper_drift_bps,
        baseline_drift_bps=args.baseline_drift_bps,
        ledger=ledger,
        training_data=training_data,
        oos_equity=wf.stitched_equity if len(wf.stitched_equity) > 1 else None,
    )
    out_dir = Path(args.reports_dir) / sweep_id
    out_dir.mkdir(parents=True, exist_ok=True)
    write_eligibility_artifact(result, out_dir / "eligibility.json")
    # Save the stitched OOS equity curve so the dashboard can re-render it
    if len(wf.stitched_equity) > 1:
        try:
            wf.stitched_equity.to_frame("equity").to_parquet(out_dir / "oos_equity.parquet")
        except Exception as e:  # noqa: BLE001
            print(f"WARN: failed to save oos_equity.parquet: {e}", file=sys.stderr)
    print(f"\nEligibility for {strategy.name}: {'PASSED' if result.passed else 'FAILED'}")
    print(f"  DSR: {result.dsr:.3f} (deflated_value {result.deflated_value:.3f}, N trials {result.n_trials_used})")
    print(f"  Stability pass: {result.stability_pass}")
    print(f"  Regime pass:    {result.regime_pass}")
    print(f"  Paper drift:    {result.paper_drift_pass}")
    if result.reasons:
        print("  Reasons:")
        for r in result.reasons:
            print(f"    - {r}")
    print(f"\nArtifact: {out_dir / 'eligibility.json'}")
    return 0 if result.passed else 1


def cmd_report(args) -> int:
    # Re-run backtest and walk-forward, then full report.
    print("Report mode invokes walkforward + backtest with full plots.")
    return cmd_walkforward(args)


def cmd_extended_evaluate(args) -> int:
    """Evaluate a 3-asset strategy using the extended (pre-2005) historical dataset.

    Builds (or loads) the synthetic SPY/TLT/GLD snapshot back to 1962 and runs
    the full walk-forward + eligibility evaluation on the extended window.
    """
    strat_cls = get_strategy(args.strategy)
    strategy = strat_cls()
    if not all(t in strategy.UNIVERSE for t in ("SPY", "TLT", "GLD")):
        raise SystemExit(
            f"extended-evaluate only supports 3-asset strategies that use SPY+TLT+GLD. "
            f"{strategy.name!r} has universe {strategy.UNIVERSE}."
        )

    print(f"Building extended snapshot for {strategy.name} …")
    snap = build_extended_snapshot(
        cache_dir=args.cache_dir,
        extended_raw_dir=getattr(args, "extended_raw_dir", ".cache/extended_raw"),
        start=args.start or EXTENDED_START,
        end=args.end,
        force=getattr(args, "force_rebuild", False),
    )
    d0, d1 = snap.date_range()
    total_years = (d1 - d0).days / 365.25
    print(f"Extended snapshot: {snap.hash} — {d0.date()} → {d1.date()} ({total_years:.1f} yrs)")

    # Reuse cmd_evaluate logic but inject our extended snapshot
    # Override snapshot-related attributes on args
    args.snapshot_hash = snap.hash
    return cmd_evaluate(args)


def cmd_paper_init(args) -> int:
    """Initialize a paper-trading session (creates session JSON, takes initial snapshot)."""
    strat_cls = get_strategy(args.strategy)
    strategy = strat_cls()
    today = pd.Timestamp.today().strftime("%Y-%m-%d")
    start = args.start or (pd.Timestamp.today() - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
    provider = EquityDataProvider(cache_dir=args.cache_dir)
    snap = provider.fetch_and_snapshot(list(strategy.UNIVERSE), start, today)
    session_id = args.session_id or f"{strategy.name}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    # If Alpaca creds present, record account state at init so we can isolate session
    # P&L from drift on pre-existing positions (e.g., from other bots on the same account).
    broker_for_baseline = None
    cfg = AlpacaConfig.from_env()
    if cfg is not None and not args.simulate:
        try:
            broker_for_baseline = AlpacaPaperBroker(cfg)
            print(f"Recording Alpaca account baseline from {cfg.base_url}...")
        except Exception as e:  # noqa: BLE001
            print(f"WARN: could not connect to Alpaca for baseline: {e}", file=sys.stderr)
            broker_for_baseline = None
    session = init_session(
        session_id=session_id,
        kind=args.kind,
        strategy=strategy,
        target_days=args.days,
        initial_capital=args.initial_capital,
        snapshot=snap,
        session_dir=Path(args.session_dir),
        broker=broker_for_baseline,
    )
    print(f"Initialized paper session: {session.session_id}")
    print(f"  Strategy: {session.strategy_name}")
    print(f"  Universe: {session.universe}")
    print(f"  Target days: {session.target_days}")
    print(f"  Initial capital: ${session.initial_capital:,.2f}")
    print(f"  Initial snapshot hash: {session.initial_snapshot_hash}")
    print(f"  Session file: {Path(args.session_dir) / (session.session_id + '.json')}")
    print()
    print("Next steps:")
    if not (os.environ.get("ALPACA_API_KEY") and os.environ.get("ALPACA_API_SECRET")):
        print("  1. (recommended) Set ALPACA_API_KEY and ALPACA_API_SECRET in your env (paper keys).")
        print("  2. Run `trade --mode paper-tick --session-id " + session.session_id + "` once per trading day.")
        print("     Or use `--simulate` to develop without live Alpaca.")
    else:
        print("  1. Run `trade --mode paper-tick --session-id " + session.session_id + "` once per trading day.")
    print(f"  2. View progress: `streamlit run strategy_core/dashboard/app.py`")
    return 0


def cmd_paper_tick(args) -> int:
    """Run one paper-trading cycle for an existing session."""
    if not args.session_id:
        sessions = list_sessions(Path(args.session_dir))
        if not sessions:
            raise SystemExit("No sessions found. Run `trade --mode paper-init` first.")
        # Use most recent active session
        for sid in reversed(sessions):
            s = PaperSession.load(sid, Path(args.session_dir))
            if s.status == "active":
                args.session_id = sid
                break
        else:
            raise SystemExit("No active sessions. All are completed or halted.")
    session = PaperSession.load(args.session_id, Path(args.session_dir))
    strat_cls = get_strategy(session.strategy_name)
    provider = EquityDataProvider(cache_dir=args.cache_dir)

    broker = None
    if not args.simulate:
        cfg = AlpacaConfig.from_env()
        if cfg is None:
            raise SystemExit(
                "Live mode requires ALPACA_API_KEY + ALPACA_API_SECRET env vars. "
                "Use --simulate to run in simulated-drift mode without live Alpaca."
            )
        broker = AlpacaPaperBroker(cfg)

    cycle = run_paper_cycle(
        session_id=args.session_id,
        strategy_factory=strat_cls,
        data_provider=provider,
        broker=broker,
        session_dir=Path(args.session_dir),
        fresh_snapshot_end=args.end,
        simulated_drift_bps=args.simulated_drift_bps,
        seed=args.seed,
    )
    print(f"Cycle {cycle.cycle_index} completed for session {args.session_id}")
    print(f"  Date:               {cycle.date}")
    print(f"  Mode:               {cycle.mode}")
    print(f"  Expected equity:    ${cycle.expected_equity:,.2f}")
    print(f"  Actual equity:      ${cycle.actual_equity:,.2f}")
    print(f"  Daily drift:        {cycle.drift_bps:+.2f} bps")
    print(f"  Cumulative drift:   {cycle.cumulative_drift_bps:+.2f} bps")
    print(f"  Orders placed:      {len(cycle.orders_placed)}")
    # Update session status check
    session_after = PaperSession.load(args.session_id, Path(args.session_dir))
    day = session_after.n_cycles_completed
    target = session_after.target_days
    print(f"  Session progress:   {day} / {target} ({session_after.status})")

    # Telegram notifications — daily summary + milestone alerts
    try:
        from ..execution.notifier import notify_paper_tick, notify_session_milestone
        import statistics
        drifts = [abs(c.drift_bps) for c in session_after.cycles]
        median_drift = statistics.median(drifts) if drifts else 0.0
        notify_paper_tick(
            args.session_id,
            day=day,
            target=target,
            drift_bps=cycle.drift_bps,
            cumulative_bps=cycle.cumulative_drift_bps,
            strategy=session_after.strategy_name,
            actual_equity=cycle.actual_equity,
            expected_equity=cycle.expected_equity,
        )
        notify_session_milestone(
            args.session_id,
            day=day,
            target=target,
            strategy=session_after.strategy_name,
            median_drift_bps=median_drift,
        )
    except Exception as _tg_err:  # noqa: BLE001
        pass  # Never fail the tick over a notification error

    return 0


def cmd_paper_status(args) -> int:
    """Print compact status of all paper sessions."""
    sessions = list_sessions(Path(args.session_dir))
    if not sessions:
        print("No paper sessions.")
        return 0
    for sid in sessions:
        s = PaperSession.load(sid, Path(args.session_dir))
        latest = s.cycles[-1] if s.cycles else None
        print(f"[{s.status}] {sid}")
        print(f"  strategy={s.strategy_name}  cycles={s.n_cycles_completed}/{s.target_days}  started={s.started_at[:10]}")
        if latest:
            print(f"  latest: date={latest.date}  daily_drift={latest.drift_bps:+.2f}bps  cum_drift={latest.cumulative_drift_bps:+.2f}bps")
        if s.halt_reason:
            print(f"  halt: {s.halt_reason}")
    return 0


def cmd_dashboard(args) -> int:
    """Launch the Streamlit dashboard."""
    import shutil
    import subprocess
    streamlit_exe = shutil.which("streamlit") or str(Path(sys.executable).parent / "streamlit")
    if not Path(streamlit_exe).exists() and not shutil.which("streamlit"):
        raise SystemExit("streamlit not found. Run `pip install streamlit plotly` in your venv.")
    app_path = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
    cmd = [streamlit_exe, "run", str(app_path), "--server.headless", "true" if args.headless else "false"]
    if args.port:
        cmd += ["--server.port", str(args.port)]
    print(f"Launching dashboard: {' '.join(cmd)}")
    return subprocess.call(cmd)


def cmd_doctor(args) -> int:
    """Self-check: verify data sources, snapshot cache, paper session health, and Alpaca connectivity."""
    import subprocess
    import shutil

    ok = True
    checks: list[tuple[str, bool, str]] = []

    # 1. Python environment
    checks.append(("Python ≥ 3.11", sys.version_info >= (3, 11), sys.version.split()[0]))

    # 2. Required packages
    for pkg in ("pandas", "numpy", "yfinance", "streamlit", "plotly", "requests", "pyarrow"):
        try:
            m = __import__(pkg)
            ver = getattr(m, "__version__", "?")
            checks.append((f"pkg:{pkg}", True, ver))
        except ImportError:
            checks.append((f"pkg:{pkg}", False, "NOT INSTALLED"))
            ok = False

    # 3. FRED reachability (lightweight HEAD request)
    try:
        import requests as _req
        r = _req.head("https://fred.stlouisfed.org", timeout=5)
        checks.append(("FRED reachable", r.status_code < 500, f"HTTP {r.status_code}"))
    except Exception as e:  # noqa: BLE001
        checks.append(("FRED reachable", False, str(e)))
        ok = False

    # 4. yfinance reachability (try a tiny download)
    try:
        import yfinance as yf
        df = yf.Ticker("SPY").history(period="2d", auto_adjust=False, actions=False, interval="1d")
        checks.append(("yfinance:SPY", not df.empty, f"{len(df)} bars"))
    except Exception as e:  # noqa: BLE001
        checks.append(("yfinance:SPY", False, str(e)))

    # 5. Alpaca connectivity (optional — only checked if creds present)
    alpaca_creds = bool(
        (os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY"))
        and (os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_API_SECRET"))
    )
    if alpaca_creds:
        try:
            cfg = AlpacaConfig.from_env()
            broker = AlpacaPaperBroker(cfg)
            acct = broker.get_account()
            checks.append(("Alpaca paper account", True, f"equity≈${float(acct.get('equity',0)):,.0f}"))
        except Exception as e:  # noqa: BLE001
            checks.append(("Alpaca paper account", False, str(e)))
            ok = False
    else:
        checks.append(("Alpaca credentials", None, "not set (optional)"))

    # 6. Snapshot cache
    cache = Path(args.cache_dir)
    if cache.exists():
        n = len([d for d in cache.iterdir() if d.is_dir()])
        checks.append(("Snapshot cache", True, f"{n} snapshots in {cache}"))
    else:
        checks.append(("Snapshot cache", False, f"{cache} does not exist"))

    # 7. Reports directory
    rdir = Path(args.reports_dir)
    checks.append(("Reports dir", rdir.exists(), str(rdir)))

    # 8. Paper sessions
    sessions = list_sessions(Path(args.session_dir))
    n_active = 0
    for sid in sessions:
        try:
            s = PaperSession.load(sid, Path(args.session_dir))
            if s.status == "active":
                n_active += 1
        except Exception:  # noqa: BLE001
            pass
    checks.append(("Paper sessions", True, f"{len(sessions)} total, {n_active} active"))

    # 9. Dashboard health.json
    health_path = Path(args.reports_dir) / "health.json"
    if health_path.exists():
        import time as _time
        age_minutes = (_time.time() - health_path.stat().st_mtime) / 60
        if age_minutes < 15:
            checks.append(("Dashboard health", True, f"last seen {age_minutes:.0f}m ago"))
        else:
            checks.append(("Dashboard health", False, f"stale ({age_minutes:.0f}m since last render) — dashboard may not be running"))
    else:
        checks.append(("Dashboard health", None, "health.json not found (dashboard never ran or different CWD)"))

    # 10. Paper error logs
    err_logs = list(Path(args.session_dir).glob("*.errors.jsonl")) if Path(args.session_dir).exists() else []
    total_errors = 0
    for p in err_logs:
        with p.open(encoding="utf-8") as f:
            total_errors += sum(1 for line in f if line.strip())
    if total_errors == 0:
        checks.append(("Paper error logs", True, "no errors logged"))
    else:
        checks.append(("Paper error logs", False, f"{total_errors} error(s) in {len(err_logs)} session(s) — check paper_sessions/*.errors.jsonl"))

    # 11. Telegram notifier
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_TOKEN")
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID")
    tg_enabled = os.environ.get("TELEGRAM_ENABLED", "").lower() in ("1", "true", "yes")
    if tg_token and tg_chat and tg_enabled:
        checks.append(("Telegram notifier", True, f"enabled — chat_id …{tg_chat[-4:]}"))
    else:
        checks.append(("Telegram notifier", None, "disabled (set TELEGRAM_ENABLED=true + TOKEN + CHAT_ID to enable)"))

    # 12. Live-trading readiness gate
    rdir2 = Path(args.reports_dir)
    import json as _json, glob as _glob
    grade_a_b = []
    if rdir2.exists():
        for epath in sorted(rdir2.glob("*/eligibility.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                art = _json.loads(epath.read_text(encoding="utf-8"))
                name = art.get("strategy_name", "?")
                reasons = art.get("reasons", [])
                has_only_drift = reasons == ["Paper drift not measured (need 30-day SPY baseline + candidate strategy paper run)"]
                if art.get("dsr", 0) >= 0.95 and art.get("stability_pass") and art.get("regime_pass"):
                    if has_only_drift:
                        grade_a_b.append(f"{name}: Grade C — completes paper drift ({art.get('strategy_name')})")
                    elif not reasons:
                        grade_a_b.append(f"{name}: Grade A/B — APPROVED for live capital")
            except Exception:  # noqa: BLE001
                pass
    if grade_a_b:
        # deduplicate by strategy name (keep latest)
        seen: set[str] = set()
        deduped = []
        for entry in grade_a_b:
            sname = entry.split(":")[0]
            if sname not in seen:
                seen.add(sname)
                deduped.append(entry)
        checks.append(("Live-trading readiness", True, "; ".join(deduped[:3])))
    else:
        checks.append(("Live-trading readiness", False, "No strategy has passed all gates yet"))

    # ── Print results ──────────────────────────────────────────────────────────
    print("\n── Strategy Core Doctor ──────────────────────────────────────────────")
    width = max(len(c[0]) for c in checks) + 2
    for name, passed, detail in checks:
        if passed is True:
            icon = "✓"
        elif passed is False:
            icon = "✗"
            ok = False
        else:
            icon = "–"
        print(f"  {icon}  {name:<{width}} {detail}")
    print("──────────────────────────────────────────────────────────────────────")
    if ok:
        print("  All checks passed.\n")
    else:
        print("  One or more checks FAILED — see above.\n")
        try:
            from ..execution.notifier import notify_doctor_alert
            failed = [f"{n}: {d}" for n, p, d in checks if p is False]
            notify_doctor_alert("doctor check failed", "\n".join(failed[:5]))
        except Exception:  # noqa: BLE001
            pass
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="trade")
    p.add_argument(
        "--mode",
        choices=[
            "list-strategies",
            "snapshot",
            "backtest",
            "walkforward",
            "drift-calibration",
            "evaluate",
            "extended-evaluate",
            "report",
            "paper-init",
            "paper-tick",
            "paper-status",
            "dashboard",
            "doctor",
        ],
        required=True,
    )
    _add_common_args(p)
    p.add_argument("--tickers", help="Comma-separated tickers (snapshot mode)")
    p.add_argument("--train-years", type=float, default=5.0)
    p.add_argument("--test-years", type=float, default=1.0)
    p.add_argument("--step-years", type=float, default=1.0)
    p.add_argument("--days", type=int, default=30, help="Days for drift calibration / paper session")
    p.add_argument("--simulate", action="store_true", help="Use simulated drift instead of Alpaca paper")
    p.add_argument("--simulated-drift-bps", type=float, default=15.0)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--paper-equity-csv", help="CSV with date,equity from Alpaca paper for real drift calibration")
    p.add_argument("--paper-drift-bps", type=float, help="Measured paper drift bps (for eligibility)")
    p.add_argument("--baseline-drift-bps", type=float, help="SPY baseline drift bps (for eligibility)")
    # Paper session args
    p.add_argument("--session-id", help="Session ID (paper-init creates, paper-tick uses)")
    p.add_argument("--session-dir", default=str(DEFAULT_SESSION_DIR), help="Directory for paper session JSON files")
    p.add_argument("--kind", default="drift_calibration", choices=["drift_calibration", "candidate_evaluation"])
    # Dashboard args
    p.add_argument("--port", type=int, help="Dashboard port")
    p.add_argument("--headless", action="store_true", help="Run dashboard headless (no browser auto-open)")
    # Extended-evaluate / doctor args
    p.add_argument("--extended-raw-dir", default=".cache/extended_raw", dest="extended_raw_dir",
                   help="Directory for FRED/Yahoo raw cache files (extended-evaluate)")
    p.add_argument("--force-rebuild", action="store_true", dest="force_rebuild",
                   help="Force re-download of extended raw data")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "list-strategies": cmd_list_strategies,
        "snapshot": cmd_snapshot,
        "backtest": cmd_backtest,
        "walkforward": cmd_walkforward,
        "drift-calibration": cmd_drift_calibration,
        "evaluate": cmd_evaluate,
        "extended-evaluate": cmd_extended_evaluate,
        "report": cmd_report,
        "paper-init": cmd_paper_init,
        "paper-tick": cmd_paper_tick,
        "paper-status": cmd_paper_status,
        "dashboard": cmd_dashboard,
        "doctor": cmd_doctor,
    }
    return handlers[args.mode](args)


if __name__ == "__main__":
    sys.exit(main())
