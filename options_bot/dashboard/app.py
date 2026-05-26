"""Streamlit dashboard for the options bot — dark cockpit theme.

Read-only view onto the SQLite trade log. Auto-refreshes every 30 seconds during
market hours so you can watch decisions and fills flow in.

Run with:
    streamlit run dashboard/app.py
or via the launcher:
    .\\scripts\\run_dashboard.ps1
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import data_access as da
from options_bot.settings import get_settings

# ─── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Options Bot — Paper Trading",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── CSS — dark cockpit theme ──────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@300;400;600;700&family=Inter:wght@300;400;500;600&display=swap');

/* ── Base ─────────────────────────────────────────────── */
html, body, [data-testid="stAppViewContainer"],
[data-testid="stMain"], .stApp {
    background-color: #0a0d11 !important;
    color: #c9d1d9;
}
[data-testid="block-container"] { padding-top: 1.2rem !important; }
* { font-family: 'Inter', system-ui, sans-serif; }
code, pre { font-family: 'JetBrains Mono', monospace !important; }

/* ── Sidebar ──────────────────────────────────────────── */
[data-testid="stSidebar"] {
    background-color: #0d1117 !important;
    border-right: 1px solid #1c2333 !important;
}
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] label {
    color: #8b949e !important;
    font-size: 0.78rem !important;
}
[data-testid="stSidebar"] input[type="text"] {
    background: #161b22 !important;
    color: #c9d1d9 !important;
    border: 1px solid #30363d !important;
    border-radius: 6px !important;
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.78rem !important;
}

/* ── Headings ─────────────────────────────────────────── */
h2, h3 {
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.72rem !important;
    font-weight: 700 !important;
    letter-spacing: 0.12em !important;
    text-transform: uppercase !important;
    color: #6b7a8d !important;
    border-bottom: 1px solid #1c2333;
    padding-bottom: 6px;
}

/* ── KPI cards ────────────────────────────────────────── */
.kpi-card {
    background: #111820;
    border: 1px solid #1c2733;
    border-radius: 8px;
    padding: 18px 20px 16px;
    position: relative;
    overflow: hidden;
    height: 100%;
    width: 100%;
    box-sizing: border-box;
}
.kpi-card::after {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 2px;
    background: linear-gradient(90deg, #00e5a0 0%, rgba(0,229,160,0) 100%);
}
.kpi-label {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.6rem;
    font-weight: 700;
    letter-spacing: 0.15em;
    text-transform: uppercase;
    color: #556070;
    margin-bottom: 10px;
}
.kpi-value {
    font-family: 'JetBrains Mono', monospace;
    font-size: clamp(1.1rem, 2.2vw, 1.6rem);
    font-weight: 700;
    color: #e6edf3;
    line-height: 1.1;
    margin-bottom: 8px;
    word-break: break-all;
}
.kpi-delta { font-family: 'JetBrains Mono', monospace; font-size: 0.72rem; font-weight: 500; }
.kpi-pos   { color: #00e5a0; }
.kpi-neg   { color: #ff4d6a; }
.kpi-neu   { color: #6b7a8d; }

/* ── Section headers ──────────────────────────────────── */
.sec-hdr {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 18px 0 12px;
    padding-bottom: 7px;
    border-bottom: 1px solid #1c2333;
}
.sec-hdr-text {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: #4a5568;
}
.sec-hdr-badge {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.6rem;
    font-weight: 600;
    color: #00e5a0;
    background: rgba(0,229,160,0.08);
    border: 1px solid rgba(0,229,160,0.25);
    border-radius: 4px;
    padding: 1px 7px;
    letter-spacing: 0.05em;
}

/* ── Sidebar status row ───────────────────────────────── */
.bot-status-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border-radius: 6px;
    margin: 8px 0;
    background: #111820;
    border: 1px solid #1c2333;
}
.bot-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.bot-status-label {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #c9d1d9;
}
.bot-status-time {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.62rem;
    color: #556070;
    margin-left: auto;
}

/* ── Sidebar meta ─────────────────────────────────────── */
.sidebar-meta { display: flex; flex-direction: column; gap: 4px; padding: 6px 0; }
.sidebar-meta-row { display: flex; justify-content: space-between; align-items: center; }
.sidebar-meta-key {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.62rem;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    color: #444d56;
}
.mode-badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.62rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
}

/* ── Dashboard header ─────────────────────────────────── */
.dash-header { display: flex; align-items: baseline; gap: 14px; margin-bottom: 18px; }
.dash-title {
    font-family: 'JetBrains Mono', monospace;
    font-size: 1.1rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #e6edf3;
}
.dash-sub {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.65rem;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: #556070;
}

/* ── Tabs ─────────────────────────────────────────────── */
.stTabs [data-baseweb="tab-list"] {
    background: transparent !important;
    gap: 0 !important;
    border-bottom: 1px solid #1c2333 !important;
}
.stTabs [data-baseweb="tab"] {
    background: transparent !important;
    color: #556070 !important;
    border: none !important;
    border-bottom: 2px solid transparent !important;
    border-radius: 0 !important;
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.68rem !important;
    font-weight: 700 !important;
    letter-spacing: 0.1em !important;
    text-transform: uppercase !important;
    padding: 10px 16px !important;
}
.stTabs [data-baseweb="tab"]:hover {
    color: #c9d1d9 !important;
    background: #141920 !important;
}
.stTabs [aria-selected="true"][data-baseweb="tab"] {
    color: #00e5a0 !important;
    border-bottom-color: #00e5a0 !important;
    background: transparent !important;
}
.stTabs [data-baseweb="tab-highlight"] { background: #00e5a0 !important; }
.stTabs [data-baseweb="tab-panel"] { padding-top: 16px !important; }

/* ── Buttons ──────────────────────────────────────────── */
.stButton > button {
    background: #161b22 !important;
    color: #8b949e !important;
    border: 1px solid #30363d !important;
    border-radius: 6px !important;
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.7rem !important;
    font-weight: 600 !important;
    letter-spacing: 0.06em !important;
    text-transform: uppercase !important;
}
.stButton > button:hover {
    background: #1c2333 !important;
    color: #00e5a0 !important;
    border-color: #00e5a0 !important;
}

/* ── Alerts ───────────────────────────────────────────── */
[data-testid="stAlert"] {
    background: #111820 !important;
    border: 1px solid #1c2333 !important;
    border-radius: 8px !important;
}
[data-testid="stAlert"] p { color: #6b7a8d !important; font-size: 0.8rem !important; }

/* ── Selectbox / Slider labels ────────────────────────── */
[data-testid="stSelectbox"] > div > div {
    background: #161b22 !important;
    border-color: #30363d !important;
    color: #c9d1d9 !important;
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.78rem !important;
}
[data-testid="stSelectbox"] label,
[data-testid="stSlider"] label {
    color: #6b7a8d !important;
    font-size: 0.68rem !important;
    font-family: 'JetBrains Mono', monospace !important;
    text-transform: uppercase !important;
    letter-spacing: 0.08em !important;
}

/* ── Toggle ───────────────────────────────────────────── */
[data-testid="stToggle"] label { color: #6b7a8d !important; font-size: 0.72rem !important; }

/* ── Caption ──────────────────────────────────────────── */
[data-testid="stCaptionContainer"] p, .stCaption {
    color: #2d3748 !important;
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.66rem !important;
}

/* ── Divider ──────────────────────────────────────────── */
hr { border-color: #1c2333 !important; margin: 8px 0 !important; }

/* ── Scrollbar ────────────────────────────────────────── */
::-webkit-scrollbar { width: 4px; height: 4px; }
::-webkit-scrollbar-track { background: #0a0d11; }
::-webkit-scrollbar-thumb { background: #1c2333; border-radius: 2px; }
::-webkit-scrollbar-thumb:hover { background: #30363d; }

/* ── Streamlit header bar ──────────────────────────────── */
header[data-testid="stHeader"] {
    background-color: #0d1117 !important;
    border-bottom: 1px solid #1c2333 !important;
}
[data-testid="stToolbar"] { background-color: #0d1117 !important; }
[data-testid="stDecoration"] { display: none !important; }

/* ── Plotly modebar ───────────────────────────────────── */
.modebar { background: transparent !important; }
.modebar-btn svg { fill: #30363d !important; }
.modebar-btn:hover svg { fill: #c9d1d9 !important; }
</style>
""", unsafe_allow_html=True)


# ─── Helper: KPI card HTML ─────────────────────────────────────────────────────
def _kpi(label: str, value: str, delta: str = "", positive: bool | None = None) -> str:
    if delta:
        cls = "kpi-pos" if positive is True else "kpi-neg" if positive is False else "kpi-neu"
        delta_html = f'<div class="kpi-delta {cls}">{delta}</div>'
    else:
        delta_html = ""
    return (
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'{delta_html}'
        f'</div>'
    )


# ─── Helper: section header HTML ──────────────────────────────────────────────
def _sec(title: str, badge: str = "") -> str:
    badge_html = f'<span class="sec-hdr-badge">{badge}</span>' if badge else ""
    return f'<div class="sec-hdr"><span class="sec-hdr-text">{title}</span>{badge_html}</div>'


# ─── Dark base layout for all Plotly charts ───────────────────────────────────
_CB = dict(
    template="plotly_dark",
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="#0e1520",
    font=dict(family="JetBrains Mono, monospace", color="#6b7a8d", size=11),
    xaxis=dict(gridcolor="#1c2333", linecolor="#1c2333", tickfont=dict(size=10)),
    yaxis=dict(gridcolor="#1c2333", linecolor="#1c2333", tickfont=dict(size=10)),
    legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=10)),
    hoverlabel=dict(
        bgcolor="#161b22", bordercolor="#30363d",
        font_family="JetBrains Mono, monospace",
    ),
)


# ─── Sidebar ──────────────────────────────────────────────────────────────────
st.sidebar.markdown(
    '<div style="font-family:\'JetBrains Mono\',monospace;font-size:0.9rem;font-weight:700;'
    'letter-spacing:0.08em;text-transform:uppercase;color:#e6edf3;padding:4px 0 2px">'
    'Options Bot</div>'
    '<div style="font-family:\'JetBrains Mono\',monospace;font-size:0.6rem;'
    'letter-spacing:0.14em;text-transform:uppercase;color:#556070;margin-bottom:12px">'
    'Paper Trading Cockpit</div>',
    unsafe_allow_html=True,
)

try:
    settings = get_settings()
    db_path_default = settings.db_path
    trading_mode = settings.trading_mode
except Exception as e:
    st.sidebar.error(f"Settings error: {e}")
    db_path_default = "./data/options_bot.db"
    trading_mode = "?"

db_path = st.sidebar.text_input("SQLite DB path", value=db_path_default)
auto_refresh = st.sidebar.toggle("Auto-refresh (30s)", value=True)

_mode_color = "#00e5a0" if str(trading_mode).lower() == "paper" else "#ff4d6a"
st.sidebar.markdown(
    f'<div class="sidebar-meta"><div class="sidebar-meta-row">'
    f'<span class="sidebar-meta-key">Mode</span>'
    f'<span class="mode-badge" style="background:{_mode_color}1a;color:{_mode_color};'
    f'border:1px solid {_mode_color}44">{str(trading_mode).upper()}</span>'
    f'</div></div>',
    unsafe_allow_html=True,
)

if not Path(db_path).exists():
    st.warning(
        f"No database at `{db_path}` yet. Click **Run one tick** to fire a single "
        "scan + manage cycle against Alpaca paper — this creates the DB and the "
        "dashboard reloads with data."
    )

    # simulate.py and config.yaml live at the project root (dashboard/ is one level deep).
    _project_root = Path(__file__).resolve().parent.parent

    _col_btn, _col_hint = st.columns([1, 3])
    if _col_btn.button("▶ Run one tick", type="primary"):
        with st.spinner("Running `python simulate.py --once` — scanning regimes, "
                        "managing positions… (30–60s)"):
            _proc = subprocess.run(
                [sys.executable, "simulate.py", "--once"],
                cwd=str(_project_root),
                capture_output=True,
                text=True,
                timeout=300,
            )
        _output = (_proc.stdout or "") + (_proc.stderr or "")
        if _proc.returncode == 0 and Path(db_path).exists():
            st.success("Tick complete. Reloading dashboard…")
            with st.expander("Run output"):
                st.code(_output or "(no output)", language="text")
            time.sleep(1)
            st.rerun()
        else:
            st.error(
                f"`simulate.py` exited with code {_proc.returncode}. "
                f"Most common cause: missing or invalid Alpaca keys in "
                f"`options_bot/.env` (copy `.env.example` and fill in)."
            )
            with st.expander("Run output", expanded=True):
                st.code(_output or "(no output)", language="text")
    _col_hint.caption(
        "Equivalent to: `cd options_bot && python simulate.py --once`. "
        "Requires `.env` with Alpaca paper keys."
    )
    st.stop()


# ─── Bot freshness (sidebar) ───────────────────────────────────────────────────
freshness = da.bot_freshness(db_path)
_dot_color = {
    "live": "#00e5a0", "stale": "#ffd60a", "offline": "#ff4d6a",
    "no_activity": "#444d56", "no_db": "#444d56",
}[freshness["status"]]
_status_label = {
    "live": "Live", "stale": "Idle", "offline": "Offline",
    "no_activity": "No data", "no_db": "No DB",
}[freshness["status"]]
_mins = freshness["minutes_since"]
_mins_str = f"{_mins:.0f}m ago" if _mins is not None else ""
st.sidebar.markdown(
    f'<div class="bot-status-row">'
    f'<span class="bot-dot" style="background:{_dot_color};box-shadow:0 0 6px {_dot_color}88"></span>'
    f'<span class="bot-status-label">{_status_label}</span>'
    f'<span class="bot-status-time">{_mins_str}</span>'
    f'</div>',
    unsafe_allow_html=True,
)


# ─── KPI strip ────────────────────────────────────────────────────────────────
kpi_data = da.kpis(db_path)

st.markdown(
    '<div class="dash-header">'
    '<span class="dash-title">&#9655; Options Bot</span>'
    '<span class="dash-sub">Live Paper Trading</span>'
    '</div>',
    unsafe_allow_html=True,
)

_c1, _c2, _c3, _c4, _c5 = st.columns([2, 2, 1, 1, 1])

_equity_display = f"${kpi_data['latest_equity']:,.2f}" if kpi_data["latest_equity"] is not None else "—"
_c1.markdown(_kpi("Account Equity", _equity_display), unsafe_allow_html=True)

if kpi_data["day_pnl_dollars"] is not None and kpi_data["day_pnl_pct"] is not None:
    _pos = kpi_data["day_pnl_dollars"] >= 0
    _c2.markdown(_kpi(
        "Day P&L",
        f"${kpi_data['day_pnl_dollars']:+,.2f}",
        f"{kpi_data['day_pnl_pct']:+.2%}",
        positive=_pos,
    ), unsafe_allow_html=True)
else:
    _c2.markdown(_kpi("Day P&L", "—"), unsafe_allow_html=True)

_c3.markdown(_kpi("Open Trades", str(kpi_data["open_trades"])), unsafe_allow_html=True)
_c4.markdown(_kpi("Closed Trades", str(kpi_data["closed_trades"])), unsafe_allow_html=True)
_c5.markdown(_kpi("Decisions / 1h", str(kpi_data["decisions_last_hour"])), unsafe_allow_html=True)


# ─── Tabs ─────────────────────────────────────────────────────────────────────
tab_overview, tab_positions, tab_trades, tab_decisions, tab_regimes, tab_strategy = st.tabs(
    ["Overview", "Open Positions", "Closed Trades", "Decision Log", "Regimes", "By Strategy"]
)


# ─── Overview ─────────────────────────────────────────────────────────────────
with tab_overview:
    st.markdown(_sec("Equity Curve & Drawdown"), unsafe_allow_html=True)
    eq = da.equity_curve_with_drawdown(db_path)
    if eq.empty:
        st.info("No equity history yet. The bot writes equity on every scan tick during RTH.")
    else:
        fig_eq = go.Figure()
        fig_eq.add_trace(go.Scatter(
            x=eq["ts"], y=eq["equity"], name="Equity",
            line=dict(color="#00e5a0", width=2),
            fill="tozeroy", fillcolor="rgba(0,229,160,0.05)",
        ))
        fig_eq.add_trace(go.Scatter(
            x=eq["ts"], y=eq["peak"], name="Peak",
            line=dict(color="#30363d", width=1, dash="dot"),
        ))
        fig_eq.update_layout(
            **_CB, height=300, hovermode="x unified",
            yaxis_title="Equity ($)",
            margin=dict(t=10, b=10, l=50, r=10),
        )
        st.plotly_chart(fig_eq, use_container_width=True)

        fig_dd = go.Figure()
        fig_dd.add_trace(go.Scatter(
            x=eq["ts"], y=eq["drawdown_pct"], name="Drawdown",
            fill="tozeroy", line=dict(color="#ff4d6a", width=1),
            fillcolor="rgba(255,77,106,0.12)",
        ))
        fig_dd.update_layout(
            **_CB, height=160,
            yaxis_tickformat=".1%", yaxis_title="Drawdown",
            margin=dict(t=0, b=10, l=50, r=10),
        )
        st.plotly_chart(fig_dd, use_container_width=True)

    st.markdown(_sec("Decision Activity", "last 24h"), unsafe_allow_html=True)
    hourly = da.decisions_per_hour(db_path, hours=24)
    if hourly.empty:
        st.info("No decisions in the last 24 hours.")
    else:
        action_colors = {
            "enter": "#00e5a0", "skip": "#2d3748",
            "exit": "#f18f01", "manage": "#5c80bc", "scan": "#2e86ab",
        }
        fig_act = go.Figure()
        for action_name in sorted(hourly["action"].unique()):
            subset = hourly[hourly["action"] == action_name]
            fig_act.add_trace(go.Bar(
                x=subset["hour"], y=subset["n"], name=action_name,
                marker_color=action_colors.get(action_name, "#555"),
            ))
        fig_act.update_layout(
            **_CB, height=240, barmode="stack", legend_title=None,
            yaxis_title="Decisions",
            margin=dict(t=10, b=10, l=50, r=10),
        )
        st.plotly_chart(fig_act, use_container_width=True)


# ─── Open positions ────────────────────────────────────────────────────────────
with tab_positions:
    st.markdown(_sec("Open Positions"), unsafe_allow_html=True)
    positions = da.open_positions(db_path)
    if positions.empty:
        st.info("No open positions. The bot will open positions when regime + conviction line up "
                "and all risk gates pass.")
    else:
        display = positions[[
            "id", "opened", "symbol", "strategy", "regime_at_entry", "legs",
            "expiry", "credit_or_debit", "max_loss", "max_profit",
            "delta", "vega", "theta", "broker_order_id",
        ]].copy()
        display.columns = [
            "ID", "Opened (UTC)", "Symbol", "Strategy", "Regime", "Legs",
            "Expiry", "Credit/Debit", "Max Loss", "Max Profit",
            "Delta", "Vega", "Theta", "Broker Order ID",
        ]
        st.dataframe(display, use_container_width=True, hide_index=True)

        st.markdown(_sec("Entry Rationale"), unsafe_allow_html=True)
        for _, row in positions.head(10).iterrows():
            st.markdown(
                f'<div style="font-family:\'JetBrains Mono\',monospace;font-size:0.78rem;'
                f'padding:6px 0;border-bottom:1px solid #1c2333;color:#8b949e">'
                f'<span style="color:#00e5a0;font-weight:700">{row["symbol"]}</span>'
                f' <span style="color:#556070">·</span> '
                f'<span style="color:#6b7a8d">{row["strategy"]}</span>'
                f'<span style="color:#444d56"> — {row["rationale"]}</span></div>',
                unsafe_allow_html=True,
            )


# ─── Closed trades ─────────────────────────────────────────────────────────────
with tab_trades:
    st.markdown(_sec("Closed Trades"), unsafe_allow_html=True)
    closed = da.closed_trades(db_path, limit=300)
    if closed.empty:
        st.info("No closed trades yet.")
    else:
        display = closed[[
            "id", "opened", "closed", "symbol", "strategy", "regime_at_entry",
            "legs", "credit_or_debit", "exit_reason", "realized_pnl",
        ]].copy()
        display.columns = [
            "ID", "Opened", "Closed", "Symbol", "Strategy", "Regime",
            "Legs", "Credit/Debit", "Exit reason", "Realized P&L",
        ]

        def _color_pnl(val: float) -> str:
            if pd.isna(val):
                return ""
            color = "#00e5a0" if val > 0 else "#ff4d6a" if val < 0 else "#556070"
            return f"color: {color}; font-weight: 600; font-family: 'JetBrains Mono', monospace"

        styled = display.style.map(_color_pnl, subset=["Realized P&L"]).format(
            {"Realized P&L": lambda v: "—" if pd.isna(v) else f"${v:+,.2f}"},
            na_rep="—",
        )
        st.dataframe(styled, use_container_width=True, hide_index=True)


# ─── Decision log ──────────────────────────────────────────────────────────────
with tab_decisions:
    st.markdown(_sec("Decision Log", "audit trail"), unsafe_allow_html=True)
    col_a, col_b = st.columns([1, 3])
    action_choice = col_a.selectbox("Filter by action", ["all", "enter", "exit", "skip", "manage"])
    limit = col_b.slider("Number of recent decisions", 50, 1000, 200, step=50)
    decisions = da.recent_decisions(db_path, limit=limit, action_filter=action_choice)
    if decisions.empty:
        st.info("No decisions yet for this filter.")
    else:
        def _color_action(val: str) -> str:
            colors = {"enter": "#00e5a0", "exit": "#f18f01", "skip": "#444d56", "manage": "#5c80bc"}
            return f"color: {colors.get(val, '#6b7a8d')}; font-weight: 700; font-family: 'JetBrains Mono', monospace"

        styled = decisions.style.map(_color_action, subset=["action"])
        st.dataframe(styled, use_container_width=True, hide_index=True)


# ─── Regimes ───────────────────────────────────────────────────────────────────
with tab_regimes:
    st.markdown(_sec("Latest Regime Per Symbol"), unsafe_allow_html=True)
    regimes = da.latest_regime_per_symbol(db_path)
    if regimes.empty:
        st.info("No regime classifications logged yet.")
    else:
        regime_color = {
            "high_iv_ranging": "#2e86ab",
            "low_iv_trending": "#00e5a0",
            "high_iv_event": "#f18f01",
            "low_iv_ranging": "#7c5cbf",
            "indeterminate": "#444d56",
        }
        display = regimes.copy()
        display["regime_color"] = display["regime"].map(lambda r: regime_color.get(r, "#444d56"))
        # Pre-format nullable column so Arrow serialization shows "—" instead of "None"
        display["days_to_earnings"] = pd.to_numeric(display["days_to_earnings"], errors="coerce").apply(
            lambda v: "—" if pd.isna(v) else f"{v:.0f}"
        )

        def _color_regime(val: str) -> str:
            c = regime_color.get(val, "#444d56")
            return (
                f"background-color: {c}1a; color: {c}; font-weight: 700; "
                f"font-family: 'JetBrains Mono', monospace; border-radius: 4px"
            )

        styled = display[[
            "symbol", "regime", "iv_rank", "iv_rank_source", "adx", "trend",
            "rv_20d", "days_to_earnings", "last_seen",
        ]].style.map(_color_regime, subset=["regime"]).format({
            "iv_rank": "{:.1f}", "adx": "{:.1f}", "rv_20d": "{:.2%}",
        }, na_rep="—")
        st.dataframe(styled, use_container_width=True, hide_index=True)

        # Regime legend as inline colored badges
        st.markdown(
            '<div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px">'
            + "".join(
                f'<span style="font-family:JetBrains Mono,monospace;font-size:0.65rem;'
                f'font-weight:600;padding:3px 10px;border-radius:4px;'
                f'background:{c}1a;color:{c};border:1px solid {c}33">{label}</span>'
                for label, c in [
                    ("high_iv_ranging · iron condor", "#2e86ab"),
                    ("low_iv_trending · debit spread", "#00e5a0"),
                    ("high_iv_event · straddle", "#f18f01"),
                    ("low_iv_ranging · calendar", "#7c5cbf"),
                    ("indeterminate · stand down", "#444d56"),
                ]
            )
            + "</div>",
            unsafe_allow_html=True,
        )


# ─── Strategy breakdown ────────────────────────────────────────────────────────
with tab_strategy:
    st.markdown(_sec("P&L by Strategy"), unsafe_allow_html=True)
    by_strat = da.realized_pnl_by_strategy(db_path)
    if by_strat.empty:
        st.info("No closed trades yet — strategy performance will appear here as positions exit.")
    else:
        col1, col2 = st.columns(2)
        bar_colors = [
            "#00e5a0" if pnl > 0 else "#ff4d6a" if pnl < 0 else "#444d56"
            for pnl in by_strat["total_pnl"]
        ]
        fig_bar = go.Figure(go.Bar(
            x=by_strat["strategy"], y=by_strat["total_pnl"],
            marker_color=bar_colors,
            marker_line_width=0,
        ))
        fig_bar.update_layout(
            **_CB, height=300, showlegend=False,
            yaxis_title="Total P&L ($)",
            margin=dict(t=10, b=10, l=50, r=10),
        )
        col1.plotly_chart(fig_bar, use_container_width=True)

        display = by_strat.copy()
        display["win_rate"] = display["wins"] / (display["wins"] + display["losses"])
        col2.dataframe(
            display[[
                "strategy", "closed_trades", "wins", "losses",
                "win_rate", "total_pnl", "avg_win", "avg_loss",
            ]].style.format({
                "win_rate": "{:.1%}", "total_pnl": "${:+,.2f}",
                "avg_win": lambda v: "—" if pd.isna(v) else f"${v:+,.2f}",
                "avg_loss": lambda v: "—" if pd.isna(v) else f"${v:+,.2f}",
            }, na_rep="—"),
            use_container_width=True, hide_index=True,
        )


# ─── Footer ───────────────────────────────────────────────────────────────────
st.markdown('<hr style="border-color:#1c2333;margin:20px 0 8px">', unsafe_allow_html=True)
st.markdown(
    f'<div style="font-family:JetBrains Mono,monospace;font-size:0.62rem;'
    f'color:#2d3748;display:flex;gap:16px">'
    f'<span>DB &middot; <code style="color:#444d56">{db_path}</code></span>'
    f'<span>MODE &middot; <code style="color:#444d56">{trading_mode}</code></span>'
    f'<span style="color:#1c2333">read-only</span>'
    f'</div>',
    unsafe_allow_html=True,
)

if auto_refresh:
    time.sleep(30)
    st.rerun()
