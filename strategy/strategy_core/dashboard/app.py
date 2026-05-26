"""Strategy Core — production dashboard (plain-English edition).

Sections, top to bottom:
  1. Hero with system pills
  2. Strategy selector + Confidence grade (A-F letter + 4 plain-English checks)
  3. What we trained on (data scope card)
  4. Forward-test results by period (1y / 2y / 3y / 5y / all)
  5. Current paper-trading session (reconciliation chart, drift breakdown, positions)
  6. System status (data sources, snapshot cache, account)
  7. Advanced statistics (expander — DSR, regimes, stability, etc.)
  8. Activity log (expander — cycles + ledger)
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    _env = ROOT / ".env"
    if _env.exists():
        load_dotenv(_env, override=False)
except ImportError:
    pass

from strategy_core.dashboard.theme import (  # noqa: E402
    COLORS,
    build_check_rows,
    build_table_html,
    hero,
    html_table,
    install_theme,
    kpi_strip,
    pill,
    render_card,
    render_grade_hero,
    section,
)
from strategy_core.execution.paper_runner import (  # noqa: E402
    DEFAULT_SESSION_DIR,
    PaperSession,
    list_sessions,
)
from strategy_core.reporting.eligibility import EligibilityResult  # noqa: E402
from strategy_core.reporting.grade import grade_eligibility  # noqa: E402
from strategy_core.stats.run_ledger import RunLedger  # noqa: E402
from strategy_core.strategy.registry import list_strategies  # noqa: E402

st.set_page_config(page_title="Strategy Core", page_icon="◆", layout="wide", initial_sidebar_state="expanded")
install_theme()

CACHE_DIR = Path(".cache/snapshots")
REPORTS_DIR = Path("reports")
LEDGER_PATH = Path("run_ledger.jsonl")
PROJECT_ROOT = Path.cwd()


# ── Health heartbeat ───────────────────────────────────────────────────────────
# Write health.json every render so the `doctor` command can verify the dashboard
# is alive by checking the file's modification timestamp.
def _write_health_json() -> None:
    health = {
        "status": "ok",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "uptime_pid": os.getpid(),
        "reports_dir": str(REPORTS_DIR),
    }
    try:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        (REPORTS_DIR / "health.json").write_text(
            json.dumps(health, indent=2), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001
        pass  # non-critical — never crash the dashboard over a health write


_write_health_json()


# --------------------------------- helpers ------------------------------------

def _alpaca_creds_present() -> bool:
    return bool(
        (os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY"))
        and (os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_API_SECRET"))
    )


def _check_alpaca_reachable() -> tuple[bool, str, dict | None]:
    if not _alpaca_creds_present():
        return False, "no credentials in environment", None
    try:
        from strategy_core.execution.alpaca_paper import AlpacaConfig, AlpacaPaperBroker
        cfg = AlpacaConfig.from_env()
        broker = AlpacaPaperBroker(cfg)
        acct = broker.get_account()
        return True, f"equity ${acct['equity']:,.0f}", acct
    except Exception as e:  # noqa: BLE001
        return False, str(e), None


def _list_eligibility_artifacts() -> list[dict]:
    items: list[dict] = []
    if not REPORTS_DIR.exists():
        return items
    for p in sorted(REPORTS_DIR.glob("*/eligibility.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            data["_path"] = str(p)
            data["_dir"] = str(p.parent)
            data["_mtime"] = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat()
            items.append(data)
        except Exception:
            continue
    return items


def _latest_artifact_per_strategy(artifacts: list[dict]) -> dict[str, dict]:
    """Most-recent eligibility per strategy name."""
    out: dict[str, dict] = {}
    for a in artifacts:  # already sorted desc by mtime
        name = a.get("strategy_name", "?")
        if name not in out:
            out[name] = a
    return out


def _load_oos_equity(artifact: dict) -> pd.Series | None:
    """Load saved OOS equity curve parquet if present."""
    d = artifact.get("_dir")
    if not d:
        return None
    p = Path(d) / "oos_equity.parquet"
    if not p.exists():
        return None
    try:
        df = pd.read_parquet(p)
        if "equity" in df.columns:
            s = df["equity"]
        else:
            s = df.iloc[:, 0]
        s.index = pd.to_datetime(s.index)
        return s.sort_index()
    except Exception:
        return None


def _monthly_returns_table(equity: pd.Series) -> pd.DataFrame:
    """Returns a year×month grid of monthly returns (rows=years, cols=Jan..Dec)."""
    monthly = equity.resample("ME").last().pct_change().dropna()
    df = pd.DataFrame({
        "year": monthly.index.year,
        "month": monthly.index.month,
        "ret": monthly.values,
    })
    pivot = df.pivot(index="year", columns="month", values="ret")
    # Ensure all months 1-12 present
    for m in range(1, 13):
        if m not in pivot.columns:
            pivot[m] = float("nan")
    pivot = pivot[sorted(pivot.columns)]
    pivot.columns = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return pivot.sort_index(ascending=False)


def _list_snapshots() -> list[dict]:
    items: list[dict] = []
    if not CACHE_DIR.exists():
        return items
    for d in sorted(CACHE_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        manifest = d / "manifest.json"
        if not manifest.exists():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            items.append({
                "hash": d.name, "tickers": data.get("tickers", []),
                "start": data.get("start"), "end": data.get("end"),
                "created_at": data.get("created_at"),
            })
        except Exception:
            continue
    return items


def _ledger_summary() -> tuple[pd.DataFrame, dict[str, int]]:
    if not LEDGER_PATH.exists():
        return pd.DataFrame(), {}
    ledger = RunLedger(LEDGER_PATH)
    entries = ledger.read_all()
    if not entries:
        return pd.DataFrame(), {}
    df = pd.DataFrame([{
        "timestamp": e.timestamp, "strategy_class": e.strategy_class,
        "family_id": e.family_id, "mode": e.mode,
        "fold_index": e.fold_index, "sweep_id": e.sweep_id,
    } for e in entries])
    counts = {fam: ledger.count_trials_for_family(fam) for fam in df["family_id"].unique()}
    return df, counts


def _fmt_pct(x: float, signed: bool = True) -> str:
    if x is None:
        return "—"
    sign = "+" if signed and x >= 0 else ("" if not signed else "")
    return f"{sign}{x * 100:.1f}%"


# --------------------------------- sidebar ------------------------------------

with st.sidebar:
    st.html(
        f'<div style="padding:8px 0 16px 0;border-bottom:1px solid var(--border);margin-bottom:16px;">'
        f'  <div style="font-size:16px;font-weight:700;color:var(--text);letter-spacing:-0.01em;">◆ Strategy Core</div>'
        f'  <div style="font-size:11px;color:var(--text-dim);margin-top:4px;font-family:Geist Mono,monospace;">{PROJECT_ROOT.name}</div>'
        f'</div>'
    )

    artifacts = _list_eligibility_artifacts()
    latest_per_strat = _latest_artifact_per_strategy(artifacts)
    strategy_options = sorted(latest_per_strat.keys())
    if strategy_options:
        # Show a "(extended)" suffix for strategies evaluated with synthetic history
        def _option_label(name: str) -> str:
            a = latest_per_strat[name]
            td = a.get("training_data") or {}
            if "synthetic" in str(td.get("data_source", "")).lower():
                return f"{name} (extended)"
            return name

        strategy_options_labeled = [_option_label(n) for n in strategy_options]
        # Map label → real name
        _label_to_name = {_option_label(n): n for n in strategy_options}

        selected_label = st.selectbox(
            "Strategy to inspect", strategy_options_labeled,
            help="Strategies with at least one eligibility evaluation. '(extended)' = uses synthetic pre-ETF history.",
        )
        selected_strategy_name = _label_to_name.get(selected_label, selected_label)
    else:
        selected_strategy_name = None
        st.info("Run `trade --mode evaluate --strategy <name>` from your terminal to populate strategy data.")

    sessions = list_sessions()
    if sessions:
        default_idx = 0
        for i, sid in enumerate(sessions):
            try:
                s = PaperSession.load(sid)
                if s.status == "active":
                    default_idx = i
                    break
            except Exception:
                continue
        selected_session_id = st.selectbox("Paper session", sessions, index=default_idx)
    else:
        selected_session_id = None

    refresh_secs = st.number_input("Auto-refresh (sec)", min_value=0, max_value=600, value=60, step=15)
    if refresh_secs > 0:
        st.html(f'<meta http-equiv="refresh" content="{refresh_secs}">')
    if st.button("Refresh now", width="stretch"):
        st.rerun()

    st.html(
        f'<div style="margin-top:24px;padding-top:16px;border-top:1px solid var(--border);'
        f'font-size:11px;color:var(--text-dim);font-family:Geist Mono,monospace;">'
        f'UTC {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}</div>'
    )


# --------------------------------- hero ---------------------------------------

session: PaperSession | None = None
if selected_session_id:
    try:
        session = PaperSession.load(selected_session_id)
    except Exception as e:  # noqa: BLE001
        st.error(f"Failed to load session: {e}")

alpaca_ok, alpaca_msg, alpaca_acct = _check_alpaca_reachable()

hero_pills = [
    pill("yfinance", "success"),
    pill("alpaca paper" if alpaca_ok else "alpaca offline", "success" if alpaca_ok else "neutral"),
]
if session:
    status_variant = {"active": "active", "completed": "success", "halted": "danger"}.get(session.status, "neutral")
    hero_pills.append(pill(f"session {session.status}", status_variant))

subtitle_text = "How confident are we in this strategy? · What was it trained on? · How does it perform forward?"
hero("Strategy Core", subtitle_text, " ".join(hero_pills))


# --------------------------------- confidence grade ---------------------------

if selected_strategy_name and selected_strategy_name in latest_per_strat:
    artifact = latest_per_strat[selected_strategy_name]
    # Reconstruct EligibilityResult (graceful for older artifacts missing new fields)
    try:
        # Filter to only known fields
        known = {f for f in EligibilityResult.__dataclass_fields__}
        eligibility = EligibilityResult(**{k: v for k, v in artifact.items() if k in known})
    except Exception as e:  # noqa: BLE001
        st.error(f"Could not parse eligibility artifact: {e}")
        eligibility = None

    if eligibility is not None:
        grade = grade_eligibility(eligibility)
        last_eval = artifact.get("_mtime", "")[:16].replace("T", " ")
        subline = (
            f"{selected_strategy_name} · {grade.n_passed} of {grade.n_evaluated} confidence checks pass · "
            f"last evaluated {last_eval} UTC"
        )
        check_rows_html = build_check_rows([
            {"title": c.title, "passed": c.passed, "detail": c.detail, "why_it_matters": c.why_it_matters}
            for c in grade.checks
        ])
        render_grade_hero(grade.letter, grade.score, grade.headline, subline, check_rows_html)
else:
    st.info("Pick a strategy in the sidebar to see its confidence grade.")
    eligibility = None
    artifact = None


# --------------------------------- training data ------------------------------

if eligibility is not None and eligibility.training_data:
    td = eligibility.training_data
    section("What we trained the strategy on",
            "The data the strategy was evaluated against. Forward-test results below come from out-of-sample slices of this data.")
    ticker_preview = ", ".join(td.get("tickers", [])[:8])
    if td.get("n_tickers", 0) > 8:
        ticker_preview += f", … (+{td['n_tickers'] - 8} more)"

    years_str = f"{td['total_years']:.1f}" if isinstance(td.get("total_years"), (int, float)) else "—"
    days_str = f"{td['n_trading_days']:,}" if isinstance(td.get("n_trading_days"), int) else "—"
    wf_train = td.get("walkforward_train_years", "—")
    wf_test = td.get("walkforward_test_years", "—")
    wf_step = td.get("walkforward_step_years", "—")
    wf_folds = td.get("walkforward_n_folds", "—")

    data_source = td.get("data_source", "yfinance")
    is_extended = "synthetic" in str(data_source).lower()
    synth_note = ""
    if is_extended:
        synth_note = (
            f'<div style="margin-bottom:16px;padding:10px 14px;background:rgba(59,130,246,0.08);'
            f'border:1px solid rgba(59,130,246,0.25);border-radius:6px;font-size:12px;color:var(--text-dim);">'
            f'<span style="color:#60a5fa;font-weight:600;">◈ Extended history</span> — includes synthetic pre-ETF data back to '
            f'<strong>{td.get("start_date", "?")}</strong> using FRED bond yields &amp; S&amp;P 500 total return index. '
            f'Pre-ETF prices are modelled, not traded.</div>'
        )

    body = f"""
    {synth_note}
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:20px;">
      <div>
        <div class="stat-label-small">Years of history</div>
        <div class="stat-big">{years_str}</div>
        <div class="check-detail" style="margin-top:4px;">{td.get('start_date', '?')} → {td.get('end_date', '?')}</div>
      </div>
      <div>
        <div class="stat-label-small">Trading days</div>
        <div class="stat-big">{days_str}</div>
      </div>
      <div>
        <div class="stat-label-small">Tickers</div>
        <div class="stat-big">{td.get('n_tickers', '—')}</div>
        <div class="check-detail" style="margin-top:4px;">{ticker_preview}</div>
      </div>
      <div>
        <div class="stat-label-small">Data source</div>
        <div class="stat-big" style="font-family:Outfit,sans-serif;font-size:18px;">{data_source}</div>
        <div class="check-detail" style="margin-top:4px;font-family:Geist Mono,monospace;font-size:11px;">snapshot {td.get('snapshot_hash', '')[:12]}…</div>
      </div>
      <div>
        <div class="stat-label-small">Walk-forward setup</div>
        <div class="stat-big" style="font-family:Outfit,sans-serif;font-size:16px;">
          {wf_train}y train → {wf_test}y test
        </div>
        <div class="check-detail" style="margin-top:4px;">{wf_folds} folds, step {wf_step}y</div>
      </div>
    </div>
    """
    render_card("", "", body)


# --------------------------------- forward-test results -----------------------

if eligibility is not None and eligibility.period_stats:
    section("Forward-test results by period",
            "How the strategy performed on data it was NOT trained on. The 'all' row is every out-of-sample day stitched together.")
    rows = []
    for ps in eligibility.period_stats:
        ret_pct = ps["total_return"] * 100
        cagr_pct = ps["cagr"] * 100
        mdd_pct = ps["max_drawdown"] * 100
        win_pct = ps["pct_positive_months"] * 100
        ret_html = f'<span class="{ "period-good" if ret_pct >= 0 else "period-bad"}">{ret_pct:+.1f}%</span>'
        cagr_html = f'<span class="{ "period-good" if cagr_pct >= 0 else "period-bad"}">{cagr_pct:+.1f}%</span>'
        rows.append([
            f"<strong>{ps['period_label']}</strong>",
            f"{ps['start_date'] or '—'} → {ps['end_date'] or '—'}",
            f"{ps['n_days']:,}",
            ret_html,
            cagr_html,
            f"{mdd_pct:.1f}%",
            f"{ps['sharpe']:.2f}",
            f"{win_pct:.0f}%",
        ])
    html_table(
        ["Period", "Date range", "Days", "Total return", "Annualized", "Max drawdown", "Sharpe", "Winning months"],
        rows,
        numeric_cols={2, 3, 4, 5, 6, 7},
    )


# --------------------------------- session KPIs + reconciliation --------------

if session:
    section("Current paper-trading session",
            f"{session.strategy_name} on Alpaca paper · started {session.started_at[:10]}")

    cycles = session.cycles
    latest = cycles[-1] if cycles else None
    abs_drifts = [abs(c.drift_bps) for c in cycles]
    median_abs = float(pd.Series(abs_drifts).median()) if abs_drifts else 0.0
    cumulative = latest.cumulative_drift_bps if latest else 0.0
    daily = latest.drift_bps if latest else 0.0
    actual_eq = latest.actual_equity if latest else session.initial_capital
    expected_eq = latest.expected_equity if latest else session.initial_capital

    kpis = [
        {"label": "Session status", "value": session.status.title(), "value_small": True,
         "delta": f"{session.days_remaining} days remaining"},
        {"label": "Cycles", "value": f"{session.n_cycles_completed} / {session.target_days}",
         "value_small": True, "delta": f"latest: {latest.date if latest else '—'}"},
        {"label": "Paper actual equity", "value": f"${actual_eq:,.0f}",
         "delta": f"backtest expected ${expected_eq:,.0f}",
         "delta_dir": "up" if actual_eq >= expected_eq else "down"},
        {"label": "Today's slippage", "value": f"{daily:+.2f} bps",
         "delta_dir": "down" if abs(daily) > 30 else ("up" if daily >= 0 else "down")},
        {"label": "Median |slippage|", "value": f"{median_abs:.2f} bps",
         "delta": f"threshold suggestion: {median_abs * 2:.1f} bps"},
        {"label": "Cumulative gap", "value": f"{cumulative:+.2f} bps",
         "delta_dir": "up" if cumulative >= 0 else "down"},
    ]
    kpi_strip(kpis)

    if session.status == "completed":
        st.success(
            f"Calibration **complete**. Suggested reconciliation threshold: "
            f"`{median_abs * 2:.2f} bps`. Use as `--baseline-drift-bps` in `trade --mode evaluate`."
        )

    if cycles and cycles[-1].external_value_change_usd is not None:
        chg = cycles[-1].external_value_change_usd
        if abs(chg) > 100:
            st.warning(
                f"External positions (not part of this session's strategy) have moved **${chg:+,.2f}** since session start. "
                f"Likely another bot trading the same Alpaca account. Slippage math compensates, but the signal is noisier."
            )

    if cycles:
        df = pd.DataFrame([{
            "date": pd.Timestamp(c.date), "expected": c.expected_equity, "actual": c.actual_equity,
            "drift_bps": c.drift_bps, "cumulative_drift_bps": c.cumulative_drift_bps, "mode": c.mode,
        } for c in cycles]).set_index("date").sort_index()

        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df.index, y=df["expected"], name="Backtest expected", mode="lines",
                                 line=dict(color=COLORS["primary"], width=2), hovertemplate="$%{y:,.2f}<extra></extra>"))
        fig.add_trace(go.Scatter(x=df.index, y=df["actual"], name="Paper actual", mode="lines",
                                 line=dict(color=COLORS["success"], width=2), hovertemplate="$%{y:,.2f}<extra></extra>"))
        fig.update_layout(height=320, yaxis_tickformat="$,.0f", title="Backtest expected vs paper actual")
        st.plotly_chart(fig, width="stretch")

        c1, c2 = st.columns([2, 1])
        with c1:
            bar_colors = [COLORS["success"] if v >= 0 else COLORS["danger"] for v in df["drift_bps"]]
            fig2 = go.Figure()
            fig2.add_trace(go.Bar(x=df.index, y=df["drift_bps"], name="Daily slippage",
                                  marker_color=bar_colors, marker_line_width=0,
                                  hovertemplate="%{y:+.2f} bps<extra></extra>"))
            fig2.add_trace(go.Scatter(x=df.index, y=df["cumulative_drift_bps"], name="Cumulative",
                                      mode="lines", yaxis="y2",
                                      line=dict(color=COLORS["warning"], width=2),
                                      hovertemplate="%{y:+.2f} bps cum<extra></extra>"))
            fig2.update_layout(
                height=300, title="Daily slippage with cumulative line",
                yaxis=dict(title="bps", ticksuffix=" bps"),
                yaxis2=dict(title="Cumulative", overlaying="y", side="right", ticksuffix=" bps", showgrid=False),
            )
            st.plotly_chart(fig2, width="stretch")
        with c2:
            fig3 = go.Figure()
            fig3.add_trace(go.Histogram(x=df["drift_bps"].abs(), nbinsx=12, marker_color=COLORS["primary"],
                                        marker_line_color=COLORS["border"], marker_line_width=1))
            fig3.update_layout(height=300, title="|Slippage| distribution", xaxis_title="bps", yaxis_title="count")
            st.plotly_chart(fig3, width="stretch")

        # Positions
        last = cycles[-1]
        pos_rows = []
        for t in sorted(set(last.expected_positions) | set(last.actual_positions)):
            exp = last.expected_positions.get(t, 0.0)
            act = last.actual_positions.get(t, 0.0)
            delta = act - exp
            delta_badge = pill(f"{delta:+.2f}", "success" if abs(delta) < 1 else "warning", with_dot=False)
            pos_rows.append([f"<strong>{t}</strong>", f"{exp:.4f}", f"{act:.4f}", delta_badge])
        render_card("Position reconciliation", f"As of {last.date} · mode: {last.mode}",
                    build_table_html(["Ticker", "Backtest target", "Paper actual", "Gap"], pos_rows, numeric_cols={1, 2}))


# --------------------------------- regime breakdown ---------------------------

if eligibility is not None and eligibility.regime_breakdown:
    section("Regime breakdown",
            "Which market conditions does the strategy work in? Green = lower 95% CI of Sharpe > 0 AND enough days. Red = fails. Grey = not enough days.")
    rb = eligibility.regime_breakdown
    # Render as a 2x2 grid keyed by trend × vol
    by_name = {r["regime"]: r for r in rb}
    cells_html = ""
    for name in ("bull_low_vol", "bull_high_vol", "bear_low_vol", "bear_high_vol"):
        r = by_name.get(name)
        if r is None:
            cls, status, sharpe_s, days_s, ci_s = "neutral", "not measured", "—", "—", "—"
        else:
            sharpe_s = f"{r['sharpe']:+.2f}"
            days_s = f"{r['n_days']}"
            ci_s = f"{r['lower_ci']:+.2f}" if r['lower_ci'] is not None else "n/a"
            if r["passes"]:
                cls, status = "success", "PASS"
            elif not r["has_min_days"]:
                cls, status = "neutral", "insufficient days"
            else:
                cls, status = "danger", "FAIL"
        pretty = name.replace("_", " ").title()
        cells_html += f"""
          <div style="background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:16px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
              <div style="font-size:14px;font-weight:600;color:var(--text);">{pretty}</div>
              {pill(status, cls, with_dot=False)}
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">
              <div><div class="stat-label-small">Sharpe</div><div class="stat-big" style="font-size:18px;">{sharpe_s}</div></div>
              <div><div class="stat-label-small">Lower 95% CI</div><div class="stat-big" style="font-size:18px;">{ci_s}</div></div>
              <div><div class="stat-label-small">Days</div><div class="stat-big" style="font-size:18px;">{days_s}</div></div>
            </div>
          </div>
        """
    st.html(f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">{cells_html}</div>')


# --------------------------------- equity overlay -----------------------------

# Overlay all strategies' OOS equity curves so the user can compare paths visually
if artifacts:
    section("Compare strategies — out-of-sample equity curves",
            "Each strategy's stitched walk-forward equity, normalized to $100K start.")
    fig_overlay = go.Figure()
    plotted = 0
    for name, a in latest_per_strat.items():
        eq = _load_oos_equity(a)
        if eq is None or len(eq) < 2:
            continue
        # Normalize to start at $100K
        normalized = (eq / eq.iloc[0]) * 100_000.0
        fig_overlay.add_trace(go.Scatter(
            x=normalized.index, y=normalized.values, name=name, mode="lines",
            line=dict(width=2),
            hovertemplate=f"<b>{name}</b><br>$%{{y:,.0f}}<extra></extra>",
        ))
        plotted += 1
    if plotted > 0:
        fig_overlay.update_layout(
            height=400, yaxis_tickformat="$,.0f",
            title=f"OOS equity overlay ({plotted} strategies, normalized to $100K)",
            legend=dict(orientation="h", y=1.08, x=1, xanchor="right"),
        )
        st.plotly_chart(fig_overlay, width="stretch")
    else:
        st.info("No saved OOS equity curves yet. Run `trade --mode evaluate --strategy <name>` to generate them.")

# --------------------------------- monthly returns heatmap --------------------

if eligibility is not None and artifact is not None:
    eq = _load_oos_equity(artifact)
    if eq is not None and len(eq) >= 31:
        section("Monthly returns",
                f"Per-month performance of {selected_strategy_name} across its full out-of-sample window. Green = positive month, red = negative.")
        pivot = _monthly_returns_table(eq)
        # Build heatmap with plotly
        z_vals = pivot.values * 100  # to percent
        # Custom colorscale: red below 0, green above
        max_abs = max(1.0, float(pd.Series(z_vals.flatten()).dropna().abs().max() if len(z_vals.flatten()) else 1.0))
        fig_heat = go.Figure(go.Heatmap(
            z=z_vals,
            x=pivot.columns.tolist(),
            y=[str(y) for y in pivot.index],
            text=[[(f"{v:+.1f}%" if pd.notna(v) else "") for v in row] for row in z_vals],
            texttemplate="%{text}",
            textfont=dict(family="Geist Mono, monospace", size=11),
            colorscale=[
                [0.0, "rgba(239,68,68,0.7)"],
                [0.5, "rgba(24,24,27,0.4)"],
                [1.0, "rgba(16,185,129,0.7)"],
            ],
            zmid=0, zmin=-max_abs, zmax=max_abs,
            colorbar=dict(title="%", tickfont=dict(color=COLORS["text_muted"])),
            hovertemplate="%{y} %{x}: %{z:+.2f}%<extra></extra>",
        ))
        fig_heat.update_layout(
            height=max(250, 40 * len(pivot.index) + 80),
            title=None,
            xaxis=dict(side="top", tickfont=dict(color=COLORS["text_muted"])),
            yaxis=dict(tickfont=dict(color=COLORS["text_muted"])),
            margin=dict(l=44, r=20, t=20, b=20),
        )
        st.plotly_chart(fig_heat, width="stretch")


# --------------------------------- all strategies snapshot --------------------

if artifacts:
    section("All evaluated strategies",
            "Confidence grade for every strategy with at least one evaluation. Click on a strategy in the sidebar to inspect.")
    rows = []
    for name, a in latest_per_strat.items():
        try:
            known = {f for f in EligibilityResult.__dataclass_fields__}
            elig = EligibilityResult(**{k: v for k, v in a.items() if k in known})
            g = grade_eligibility(elig)
            letter_pill = pill(f"{g.letter}  {g.score}", {"A": "success", "B": "info", "C": "warning", "D": "warning", "F": "danger"}.get(g.letter, "neutral"), with_dot=False)
            rows.append([
                f"<strong>{name}</strong>",
                letter_pill,
                f"{g.n_passed}/{g.n_evaluated}",
                pill("yes", "success") if g.eligibility_passed else pill("no", "danger"),
                f"{(elig.final_oos_return or 0) * 100:+.1f}%" if elig.final_oos_return is not None else "—",
                f"{(elig.max_drawdown or 0) * 100:.1f}%" if elig.max_drawdown is not None else "—",
                str(elig.n_trials_used),
                a.get("_mtime", "")[:16].replace("T", " "),
            ])
        except Exception:
            continue
    html_table(
        ["Strategy", "Grade", "Checks passed", "Live-eligible", "OOS return", "OOS max DD", "Trials", "Last evaluated"],
        rows, numeric_cols={2, 4, 5, 6},
    )


# --------------------------------- system status ------------------------------

ledger_df, family_counts = _ledger_summary()
snaps = _list_snapshots()

section("System status", "Data sources, snapshots, and artifacts on disk.")
col1, col2, col3 = st.columns(3)
with col1:
    yf_ok = True
    try:
        import yfinance  # noqa: F401
    except Exception:
        yf_ok = False
    stooq_ok = bool(os.environ.get("STOOQ_APIKEY"))
    rs = [
        ["yfinance", pill("available" if yf_ok else "missing", "success" if yf_ok else "danger")],
        ["Stooq", pill("apikey set" if stooq_ok else "no apikey", "success" if stooq_ok else "neutral")],
        ["Alpaca", pill(alpaca_msg, "success" if alpaca_ok else "neutral")],
    ]
    render_card("Data sources", "", build_table_html(["Source", "Status"], rs))

with col2:
    if snaps:
        snap_items = "".join(
            f"<div style='padding:8px 0;border-bottom:1px solid var(--border);'>"
            f"<div style='font-family:Geist Mono,monospace;font-size:12px;color:var(--text);'>{s['hash']}</div>"
            f"<div style='font-size:11px;color:var(--text-muted);margin-top:2px;'>"
            f"{', '.join(s['tickers'][:4])}{('…' if len(s['tickers']) > 4 else '')} · {s['start']} → {s['end']}"
            f"</div></div>"
            for s in snaps[:4]
        )
        render_card("Snapshots", f"{len(snaps)} cached", snap_items)
    else:
        render_card("Snapshots", "0 cached", "<div style='color:var(--text-dim);font-size:13px;'>No snapshots cached.</div>")

with col3:
    total_ledger = len(ledger_df) if not ledger_df.empty else 0
    total_reports = len(list(REPORTS_DIR.glob("*"))) if REPORTS_DIR.exists() else 0
    total_sessions = len(sessions)
    rs = [
        ["Run-ledger entries", f"{total_ledger}"],
        ["Report runs", f"{total_reports}"],
        ["Paper sessions", f"{total_sessions}"],
        ["Snapshot cache", f"{len(snaps)}"],
    ]
    render_card("Artifacts", "", build_table_html(["Resource", "Count"], rs, numeric_cols={1}))


# --------------------------------- advanced statistics ------------------------

if eligibility is not None:
    with st.expander("Advanced statistics (technical detail)", expanded=False):
        st.markdown(
            f"""
**Deflated Sharpe Ratio (DSR)**: `{eligibility.dsr:.4f}` (pass threshold ≥ 0.95)
The probability that the observed Sharpe is real, after penalizing for the fact that we ran {eligibility.n_trials_used} trial(s). Below 0.95 means the headline Sharpe could plausibly be the best-of-N picked by luck.

**Expected max-of-N Sharpe**: `{eligibility.expected_max_sr:.4f}`
What the *best* of {eligibility.n_trials_used} purely random strategies would be expected to produce on this universe by chance.

**Deflated value (SR − expected_max)**: `{eligibility.deflated_value:+.4f}`
Positive = observed Sharpe exceeds noise floor. Negative = observed Sharpe is below what p-hacking would deliver.

**Stability**: {"PASS" if eligibility.stability_pass else "FAIL"} — Performance survives ±10% perturbation on each hyperparameter.

**Regime conditioning**: {"PASS" if eligibility.regime_pass else "FAIL"} — Lower 95% CI of Sharpe > 0 in at least 3 of 4 regimes (bull/bear × high-vol/low-vol).

**Paper-drift gate**: {"PASS" if eligibility.paper_drift_pass else ("FAIL" if eligibility.paper_drift_pass is False else "NOT MEASURED")} — Live execution diverges from backtest by no more than 2× the SPY baseline drift.

**All failure reasons** (if any):
""" + ("\n".join(f"- {r}" for r in eligibility.reasons) if eligibility.reasons else "*(none — strategy passes all evaluated gates)*")
        )


# --------------------------------- activity log -------------------------------

if session and session.cycles:
    with st.expander(f"Session cycles ({session.session_id})", expanded=False):
        rows = []
        for c in session.cycles:
            ext_chg = (f"{c.external_value_change_usd:+,.2f}" if c.external_value_change_usd is not None else "—")
            rows.append([
                str(c.cycle_index), c.date,
                pill(c.mode, "success" if c.mode == "live" else "neutral", with_dot=False),
                f"${c.expected_equity:,.2f}", f"${c.actual_equity:,.2f}",
                f"{c.drift_bps:+.2f}", f"{c.cumulative_drift_bps:+.2f}",
                str(len(c.orders_placed)), ext_chg,
            ])
        html_table(["#", "Date", "Mode", "Expected $", "Actual $", "Daily bps", "Cum bps", "Orders", "Ext Δ $"],
                   rows, numeric_cols={0, 3, 4, 5, 6, 7, 8})

if not ledger_df.empty:
    with st.expander(f"Run-ledger (last 20 of {len(ledger_df)})", expanded=False):
        recent = ledger_df.sort_values("timestamp", ascending=False).head(20)
        rows = []
        for _, r in recent.iterrows():
            mode = r.get("mode", "")
            mode_variant = {"backtest": "info", "walkforward": "active", "sweep": "warning"}.get(mode, "neutral")
            rows.append([
                r["timestamp"][:19].replace("T", " "),
                f"<strong>{r['family_id']}</strong>",
                pill(mode, mode_variant, with_dot=False),
                str(r.get("fold_index") if r.get("fold_index") is not None else "—"),
                str(r.get("sweep_id") or "—"),
            ])
        html_table(["Timestamp", "Family", "Mode", "Fold", "Sweep"], rows)

st.html(
    f'<div style="margin-top:48px;text-align:center;color:var(--text-dim);font-size:11px;font-family:Geist Mono,monospace;">'
    f'Strategy Core · {PROJECT_ROOT} · loaded {datetime.now(timezone.utc).strftime("%H:%M:%S UTC")}'
    f'</div>'
)
