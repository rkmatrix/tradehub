"""Paper-trading session runner + simulated-drift calibration utility.

Two modes:
  - `live` mode: connects to Alpaca paper via AlpacaPaperBroker. Each cycle fetches
    latest data, generates strategy signals, submits market orders to match target
    weights, records actual vs expected equity, computes drift.
  - `simulated` mode: synthesizes Alpaca-like drift around the engine equity. Used
    to develop/test the dashboard pipeline before live keys are available.

Session lifecycle:
  - `init_session()` — creates JSON session state, takes initial snapshot, records
    initial expected positions.
  - `run_cycle()` — one tick (called daily, ideally near market close). Pulls fresh
    data, computes target positions, executes via broker, reconciles, persists.
  - Session state lives in `paper_sessions/<session_id>.json` and is the source of
    truth for the dashboard.

The 30-day SPY drift calibration and 90-day candidate-strategy paper runs both use
this machinery. See `START_PAPER_CALIBRATION.md` for the operator runbook.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from ..backtest.engine import BacktestResult, EngineConfig, run_backtest
from ..data.equity_provider import EquityDataProvider, SnapshotHandle
from ..execution.reconciliation import reconcile
from ..strategy.base import Strategy

logger = logging.getLogger(__name__)

DEFAULT_SESSION_DIR = Path("paper_sessions")


@dataclass
class CycleRecord:
    cycle_index: int
    date: str
    timestamp_utc: str
    snapshot_hash: str
    expected_equity: float
    actual_equity: float
    drift_bps: float
    cumulative_drift_bps: float
    expected_positions: dict[str, float]
    actual_positions: dict[str, float]
    orders_placed: list[dict]
    notes: str = ""
    mode: str = "simulated"  # "live" | "simulated"
    alpaca_account: dict | None = None
    # Account-isolation fields (live mode only)
    raw_total_equity: float | None = None    # full Alpaca account equity (incl. external positions)
    external_value_usd: float | None = None  # market value of positions NOT in session.universe
    external_value_change_usd: float | None = None  # diff vs external_value_at_start


@dataclass
class PaperSession:
    session_id: str
    kind: str  # "drift_calibration" | "candidate_evaluation"
    strategy_name: str
    family_id: str
    initial_snapshot_hash: str
    snapshot_start_date: str  # YYYY-MM-DD — earliest date strategy needs (lookback boundary)
    started_at: str
    target_days: int
    initial_capital: float
    universe: list[str]
    cycles: list[CycleRecord] = field(default_factory=list)
    status: str = "active"  # "active" | "completed" | "halted"
    halt_reason: str | None = None
    notes: list[str] = field(default_factory=list)
    # Shared-account isolation (live mode only)
    # If the Alpaca account had pre-existing positions in tickers OUTSIDE session.universe
    # at init time, we record their total $ value so we can subtract their drift from
    # our session's actual_equity each cycle. This isolates the session's P&L from any
    # other bot (e.g., AITradeBot_core) running on the same account.
    raw_baseline_equity: float | None = None         # total Alpaca equity at session init
    external_value_at_start: float | None = None     # value of non-universe positions at init
    external_positions_at_start: dict[str, float] = field(default_factory=dict)
    # Engine rebasing — engine's full-history backtest starts way back (snapshot_start_date),
    # but our session deploys initial_capital TODAY. We rebase the engine's path so day-0
    # of the session corresponds to engine_equity_at_session_start, then scale all metrics
    # by session.initial_capital / engine_equity_at_session_start.
    expected_equity_at_session_start: float | None = None
    engine_positions_at_session_start: dict[str, float] = field(default_factory=dict)

    @property
    def n_cycles_completed(self) -> int:
        return len(self.cycles)

    @property
    def days_remaining(self) -> int:
        return max(self.target_days - self.n_cycles_completed, 0)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True, default=str)

    @classmethod
    def from_dict(cls, data: dict) -> "PaperSession":
        cycles_raw = data.pop("cycles", [])
        sess = cls(**data)
        sess.cycles = [CycleRecord(**c) for c in cycles_raw]
        return sess

    def save(self, session_dir: Path = DEFAULT_SESSION_DIR) -> Path:
        session_dir.mkdir(parents=True, exist_ok=True)
        path = session_dir / f"{self.session_id}.json"
        path.write_text(self.to_json(), encoding="utf-8")
        return path

    @classmethod
    def load(cls, session_id: str, session_dir: Path = DEFAULT_SESSION_DIR) -> "PaperSession":
        path = session_dir / f"{session_id}.json"
        if not path.exists():
            raise FileNotFoundError(f"Session not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(data)


def list_sessions(session_dir: Path = DEFAULT_SESSION_DIR) -> list[str]:
    if not session_dir.exists():
        return []
    return sorted(p.stem for p in session_dir.glob("*.json"))


def append_session_log(log_path: Path, entry: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True, default=str) + "\n")


def log_paper_error(
    session_id: str,
    error_type: str,
    message: str,
    *,
    session_dir: Path = DEFAULT_SESSION_DIR,
    details: dict | None = None,
) -> None:
    """Write a structured error record to the session error log.

    The error log lives at ``<session_dir>/<session_id>.errors.jsonl`` and is a
    newline-delimited JSON file with one record per error event.  Each record has:

      timestamp_utc, session_id, error_type, message, details (optional dict)

    This allows external monitoring tools (dashboard, alerting, the ``doctor`` command)
    to inspect errors without parsing free-form log text.

    Error types in use (not exhaustive):
      "snapshot_fetch_failed"   — yfinance request failed
      "broker_connection_failed" — Alpaca API unreachable
      "reconciliation_failed"   — order placement failed
      "engine_error"            — backtest engine raised
      "cycle_error"             — unhandled exception in run_paper_cycle
    """
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "error_type": error_type,
        "message": message,
        "details": details or {},
    }
    err_path = session_dir / f"{session_id}.errors.jsonl"
    append_session_log(err_path, entry)
    logger.error("[paper_error] session=%s type=%s: %s", session_id, error_type, message)
    # Fire-and-forget Telegram alert for serious error types
    try:
        from .notifier import notify_error
        notify_error(session_id, error_type, message)
    except Exception:  # noqa: BLE001
        pass


def init_session(
    *,
    session_id: str,
    kind: str,
    strategy: Strategy,
    target_days: int,
    initial_capital: float,
    snapshot: SnapshotHandle,
    session_dir: Path = DEFAULT_SESSION_DIR,
    broker: Any | None = None,
) -> PaperSession:
    """Initialize a new paper session and persist its state.

    If `broker` is provided, also records the current Alpaca account state, including
    pre-existing positions NOT in `strategy.UNIVERSE` (those become "external" and
    their drift is subtracted from session metrics).
    """
    snap_start, _ = snapshot.date_range()
    sess = PaperSession(
        session_id=session_id,
        kind=kind,
        strategy_name=strategy.name,
        family_id=getattr(strategy, "FAMILY_ID", type(strategy).__name__),
        initial_snapshot_hash=snapshot.hash,
        snapshot_start_date=str(snap_start.date()),
        started_at=datetime.now(timezone.utc).isoformat(),
        target_days=target_days,
        initial_capital=initial_capital,
        universe=list(strategy.UNIVERSE),
    )
    if broker is not None:
        try:
            acct = broker.get_account()
            sess.raw_baseline_equity = float(acct["equity"])
            positions = broker.client.get_all_positions()
            external = {p.symbol: float(p.market_value) for p in positions if p.symbol not in strategy.UNIVERSE}
            sess.external_positions_at_start = external
            sess.external_value_at_start = float(sum(external.values()))
            if external:
                sess.notes.append(
                    f"Init: account had {len(external)} pre-existing non-universe positions "
                    f"worth ${sess.external_value_at_start:,.2f}: {external}. "
                    "Session drift metrics are adjusted to exclude their P&L."
                )
        except Exception as e:  # noqa: BLE001
            sess.notes.append(f"Init warning: could not read broker state: {e}")

    # Engine rebasing: run the full-history backtest now to record where the engine
    # "stands" today, so cycle-0 metrics are correctly anchored.
    try:
        result = run_backtest(strategy, snapshot, config=EngineConfig(initial_capital=initial_capital))
        sess.expected_equity_at_session_start = float(result.equity_curve.iloc[-1])
        last_pos = result.positions.iloc[-1]
        sess.engine_positions_at_session_start = {t: float(last_pos[t]) for t in strategy.UNIVERSE}
    except Exception as e:  # noqa: BLE001
        sess.notes.append(f"Init warning: could not compute engine baseline: {e}")

    sess.save(session_dir)
    return sess


def _compute_expected_state(
    strategy_factory: Callable[[], Strategy],
    snapshot: SnapshotHandle,
    initial_capital: float,
    as_of: pd.Timestamp,
) -> tuple[float, dict[str, float]]:
    """Run the engine on snapshot through `as_of` and return (equity, positions_shares)."""
    strategy = strategy_factory()
    result = run_backtest(
        strategy,
        snapshot,
        config=EngineConfig(initial_capital=initial_capital),
    )
    # Slice up to as_of
    eq = result.equity_curve.loc[:as_of]
    if len(eq) == 0:
        return initial_capital, dict.fromkeys(strategy.UNIVERSE, 0.0)
    expected_eq = float(eq.iloc[-1])
    pos_row = result.positions.loc[:as_of].iloc[-1]
    expected_positions = {t: float(pos_row[t]) for t in strategy.UNIVERSE}
    return expected_eq, expected_positions


def run_paper_cycle(
    *,
    session_id: str,
    strategy_factory: Callable[[], Strategy],
    data_provider: EquityDataProvider,
    broker: Any | None = None,  # AlpacaPaperBroker; None means simulated
    session_dir: Path = DEFAULT_SESSION_DIR,
    fresh_snapshot_end: str | None = None,  # YYYY-MM-DD; default = today
    simulated_drift_bps: float = 15.0,
    seed: int | None = None,
) -> CycleRecord:
    """Run one paper-trading cycle and persist the result to session state.

    Steps:
      1. Load session.
      2. Pull a fresh snapshot through `fresh_snapshot_end` (default: today).
      3. Run the engine on the fresh snapshot to get expected_equity and expected_positions today.
      4. Query the broker (or simulate) for actual_equity and actual_positions.
      5. If positions differ from expected, submit reconciliation orders (live mode only).
      6. Compute drift_bps (today's actual return - today's expected return).
      7. Append CycleRecord to session, save.
    """
    session = PaperSession.load(session_id, session_dir)
    if session.status != "active":
        raise RuntimeError(f"Session {session_id} not active (status={session.status})")

    strategy = strategy_factory()
    # Use the SNAPSHOT'S start (the historical lookback boundary), not the session start,
    # so the strategy has enough history to satisfy required_lookback.
    start_date = session.snapshot_start_date
    if fresh_snapshot_end is None:
        fresh_snapshot_end = pd.Timestamp.today().strftime("%Y-%m-%d")

    fresh_snapshot = data_provider.fetch_and_snapshot(
        tickers=session.universe,
        start=start_date,
        end=fresh_snapshot_end,
    )
    as_of = pd.Timestamp(fresh_snapshot_end) - pd.Timedelta(days=1)
    # Use latest available date in the snapshot to avoid going past market close
    panel = fresh_snapshot.get_close_panel(adjusted=True)
    if len(panel) == 0:
        raise RuntimeError("Fresh snapshot is empty")
    as_of = panel.index.max()

    engine_expected_equity, engine_expected_positions = _compute_expected_state(
        strategy_factory, fresh_snapshot, session.initial_capital, as_of
    )

    # Rebase to session: session expected equity goes from initial_capital → initial_capital * (engine_today / engine_at_session_start)
    if session.expected_equity_at_session_start and session.expected_equity_at_session_start > 0:
        rebase_factor = engine_expected_equity / session.expected_equity_at_session_start
        expected_equity = session.initial_capital * rebase_factor
    else:
        # Fallback: no rebase recorded → use engine equity directly (legacy)
        expected_equity = engine_expected_equity
        rebase_factor = 1.0

    # Target shares scaled so session deploys only initial_capital, not the engine's full notional
    expected_positions: dict[str, float] = {}
    for t in session.universe:
        engine_shares = engine_expected_positions.get(t, 0.0)
        if session.expected_equity_at_session_start and session.expected_equity_at_session_start > 0:
            # Proportional scale: same target weight, lower share count
            scaled = engine_shares * (session.initial_capital / session.expected_equity_at_session_start)
        else:
            scaled = engine_shares
        expected_positions[t] = scaled

    # Today's expected return (from yesterday's expected equity)
    if session.cycles:
        prev_expected = session.cycles[-1].expected_equity
        expected_ret = (expected_equity / prev_expected - 1.0) if prev_expected > 0 else 0.0
    else:
        expected_ret = 0.0  # cycle 0: by definition both expected and actual start at initial_capital

    # Determine actual_equity and actual_positions
    mode = "live" if broker is not None else "simulated"
    alpaca_acct: dict | None = None
    orders_placed: list[dict] = []
    if broker is None:
        # Simulated drift around the expected equity
        rng = np.random.default_rng(seed if seed is not None else session.n_cycles_completed)
        drift = rng.normal(0.0, simulated_drift_bps / 10_000.0)
        if session.cycles:
            prev_actual = session.cycles[-1].actual_equity
            actual_equity = prev_actual * (1 + expected_ret + drift)
        else:
            actual_equity = session.initial_capital * (1 + expected_ret + drift)
        # Simulated positions match expected exactly (no execution noise in simulation)
        actual_positions = dict(expected_positions)
    else:
        # Live broker path
        alpaca_acct = broker.get_account()
        raw_total_equity = float(alpaca_acct["equity"])
        all_positions = broker.client.get_all_positions()
        external_value_now = float(sum(
            float(p.market_value) for p in all_positions if p.symbol not in session.universe
        ))
        # Adjust actual_equity to exclude drift from external (shared-account) positions:
        # session_actual_equity = initial_capital + (raw_session_equity - raw_session_baseline)
        # where raw_session_* = total_equity - external_value
        if session.raw_baseline_equity is not None and session.external_value_at_start is not None:
            raw_session_now = raw_total_equity - external_value_now
            raw_session_baseline = session.raw_baseline_equity - session.external_value_at_start
            actual_equity = session.initial_capital + (raw_session_now - raw_session_baseline)
        else:
            # No baseline recorded (legacy session) — fall back to raw equity
            actual_equity = raw_total_equity

        broker_positions_raw = {p.symbol: float(p.qty) for p in all_positions}
        actual_positions = {t: float(broker_positions_raw.get(t, 0.0)) for t in session.universe}

        # Reconciliation orders: bring actual toward expected (universe tickers only —
        # we NEVER touch external positions even if they belong to other bots)
        for t in session.universe:
            target_shares = expected_positions[t]
            current_shares = actual_positions[t]
            delta = target_shares - current_shares
            # Round to whole shares (alpaca paper supports fractional but keep simple)
            delta_int = int(round(delta))
            if abs(delta_int) >= 1:
                order_result = broker.submit_order(symbol=t, qty=float(delta_int))
                orders_placed.append({
                    "symbol": t,
                    "qty": delta_int,
                    "side": "buy" if delta_int > 0 else "sell",
                    **{k: v for k, v in order_result.items() if k not in ("symbol", "qty")},
                })

    # Drift: cumulative actual_return - cumulative expected_return, expressed in bps
    cumulative_expected_ret = (expected_equity / session.initial_capital - 1.0)
    cumulative_actual_ret = (actual_equity / session.initial_capital - 1.0)
    cumulative_drift_bps = (cumulative_actual_ret - cumulative_expected_ret) * 10_000.0
    # Daily drift: today's diff
    if session.cycles:
        prev = session.cycles[-1]
        prev_cum_drift_bps = prev.cumulative_drift_bps
    else:
        prev_cum_drift_bps = 0.0
    daily_drift_bps = cumulative_drift_bps - prev_cum_drift_bps

    # Live-mode bookkeeping for external position tracking
    raw_eq = None
    ext_val = None
    ext_change = None
    if broker is not None:
        raw_eq = locals().get("raw_total_equity")
        ext_val = locals().get("external_value_now")
        if session.external_value_at_start is not None and ext_val is not None:
            ext_change = ext_val - session.external_value_at_start

    cycle = CycleRecord(
        cycle_index=session.n_cycles_completed,
        date=str(as_of.date()),
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        snapshot_hash=fresh_snapshot.hash,
        expected_equity=expected_equity,
        actual_equity=actual_equity,
        drift_bps=daily_drift_bps,
        cumulative_drift_bps=cumulative_drift_bps,
        expected_positions=expected_positions,
        actual_positions=actual_positions,
        orders_placed=orders_placed,
        mode=mode,
        alpaca_account=alpaca_acct,
        raw_total_equity=raw_eq,
        external_value_usd=ext_val,
        external_value_change_usd=ext_change,
    )
    session.cycles.append(cycle)
    if session.n_cycles_completed >= session.target_days:
        session.status = "completed"
    session.save(session_dir)
    append_session_log(session_dir / f"{session_id}.log.jsonl", asdict(cycle))
    return cycle


def run_paper_cycle_safe(
    *,
    session_id: str,
    session_dir: Path = DEFAULT_SESSION_DIR,
    **kwargs,
) -> CycleRecord | None:
    """Wrapper around :func:`run_paper_cycle` that catches all exceptions and writes
    them to the session's structured error log (``<session_id>.errors.jsonl``).

    Returns the ``CycleRecord`` on success or ``None`` on failure.  Callers that
    need to distinguish transient from fatal errors should inspect the error log.
    """
    import traceback as _tb

    try:
        return run_paper_cycle(session_id=session_id, session_dir=session_dir, **kwargs)
    except Exception as exc:  # noqa: BLE001
        log_paper_error(
            session_id,
            error_type=type(exc).__name__,
            message=str(exc),
            session_dir=session_dir,
            details={"traceback": _tb.format_exc()},
        )
        return None


def simulate_drift_calibration(
    expected_equity: pd.Series,
    *,
    drift_bps_per_day: float = 15.0,
    drift_std_bps: float = 5.0,
    seed: int = 0,
) -> pd.Series:
    """Generate a simulated 'paper' equity curve with realistic drift vs expected.

    Used to develop and test the reconciliation pipeline without live Alpaca keys.
    Drift is modeled as i.i.d. normal noise added daily, scaled so the average
    absolute drift matches `drift_bps_per_day` (defaults match Alpaca paper
    observations for liquid ETFs).
    """
    rng = np.random.default_rng(seed)
    daily_drifts = rng.normal(0.0, drift_bps_per_day / 10_000.0, size=len(expected_equity))
    # Cumulative drift applied to equity ratio
    expected_ret = expected_equity.pct_change().fillna(0.0)
    paper_ret = expected_ret + daily_drifts
    paper_eq = (1 + paper_ret).cumprod() * expected_equity.iloc[0]
    return pd.Series(paper_eq, index=expected_equity.index, name="simulated_paper_equity")


@dataclass
class DriftCalibrationResult:
    expected_equity: pd.Series
    paper_equity: pd.Series
    median_abs_bps: float
    p95_abs_bps: float
    max_abs_bps: float
    n_days: int
    suggested_threshold_bps: float  # 2x median, per the plan

    def summary(self) -> str:
        return (
            f"Drift calibration over {self.n_days} days:\n"
            f"  median |drift|: {self.median_abs_bps:.2f} bps\n"
            f"  p95    |drift|: {self.p95_abs_bps:.2f} bps\n"
            f"  max    |drift|: {self.max_abs_bps:.2f} bps\n"
            f"  suggested reconciliation threshold: {self.suggested_threshold_bps:.2f} bps "
            f"(= 2x median; tighten if paper-source quality justifies)"
        )


def calibrate_drift_from_curves(
    expected_equity: pd.Series,
    paper_equity: pd.Series,
) -> DriftCalibrationResult:
    """Given an expected (engine) and a paper equity curve, produce a calibration."""
    rec = reconcile(expected_equity, paper_equity, threshold_bps=10_000.0)  # threshold irrelevant here
    abs_diff = rec.aligned["diff_bps"].abs()
    median = float(abs_diff.median())
    return DriftCalibrationResult(
        expected_equity=expected_equity,
        paper_equity=paper_equity,
        median_abs_bps=median,
        p95_abs_bps=float(np.percentile(abs_diff.dropna(), 95)) if len(abs_diff.dropna()) else 0.0,
        max_abs_bps=float(abs_diff.max()),
        n_days=int(len(abs_diff)),
        suggested_threshold_bps=2.0 * median,
    )
