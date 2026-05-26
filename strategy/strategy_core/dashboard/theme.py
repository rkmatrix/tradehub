"""Design system for the Strategy Core dashboard.

Tokens, CSS, plotly template, and reusable HTML component helpers. Based on the
shadcn / Zinc dark palette via the ui-ux-pro-max design brief. 4pt spacing scale,
Outfit display font + Geist Mono for numerics, no rainbow chart colors.
"""
from __future__ import annotations

from html import escape

import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

# ----------------------------- color tokens ------------------------------------

COLORS = {
    "background":   "#09090B",
    "surface":      "#18181B",
    "surface_hover": "#1F1F23",
    "sidebar":      "#0C0C0E",
    "border":       "#27272A",
    "border_strong": "#3F3F46",
    "text":         "#FAFAFA",
    "text_muted":   "#A1A1AA",
    "text_dim":     "#71717A",
    "primary":      "#3B82F6",
    "primary_dim":  "#2563EB",
    "success":      "#10B981",
    "warning":      "#F59E0B",
    "danger":       "#EF4444",
    "info":         "#06B6D4",
    "violet":       "#A78BFA",
}

CHART_SEQUENCE = [
    COLORS["primary"],
    COLORS["success"],
    COLORS["warning"],
    COLORS["violet"],
    COLORS["info"],
    COLORS["danger"],
]

# ----------------------------- global CSS --------------------------------------

GLOBAL_CSS = f"""
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;500;600;700&family=Geist+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --bg: {COLORS['background']};
    --surface: {COLORS['surface']};
    --surface-hover: {COLORS['surface_hover']};
    --border: {COLORS['border']};
    --border-strong: {COLORS['border_strong']};
    --text: {COLORS['text']};
    --text-muted: {COLORS['text_muted']};
    --text-dim: {COLORS['text_dim']};
    --primary: {COLORS['primary']};
    --success: {COLORS['success']};
    --warning: {COLORS['warning']};
    --danger: {COLORS['danger']};
    --info: {COLORS['info']};
    --radius-sm: 4px;
    --radius:    8px;
    --radius-lg: 12px;
    --shadow:    0 1px 2px rgba(0,0,0,0.4);
    --shadow-hover: 0 4px 12px rgba(0,0,0,0.5);
  }}

  html, body, [class*="st-"], [class*="css"], div, p, span, label, table, td, th {{
    font-family: 'Outfit', system-ui, sans-serif !important;
  }}
  code, pre, .mono {{ font-family: 'Geist Mono', ui-monospace, monospace !important; font-variant-numeric: tabular-nums; }}

  /* Hide Streamlit chrome */
  #MainMenu, footer, header[data-testid="stHeader"] {{ visibility: hidden; height: 0; }}
  div[data-testid="stToolbar"] {{ display: none; }}
  div[data-testid="stDecoration"] {{ display: none; }}

  /* Page background and default padding */
  .stApp {{ background-color: var(--bg) !important; }}
  .block-container {{ padding-top: 1.25rem !important; padding-bottom: 4rem !important; max-width: 1500px; }}

  /* Sidebar */
  section[data-testid="stSidebar"] > div {{
    background-color: {COLORS['sidebar']} !important;
    border-right: 1px solid var(--border);
  }}
  section[data-testid="stSidebar"] .stSelectbox label,
  section[data-testid="stSidebar"] .stNumberInput label,
  section[data-testid="stSidebar"] .stMarkdown p {{ color: var(--text-muted); }}
  section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {{
    text-transform: uppercase; letter-spacing: 0.08em; font-size: 11px; font-weight: 600; color: var(--text-dim);
  }}

  /* Buttons */
  .stButton button, .stDownloadButton button {{
    background-color: var(--surface) !important;
    color: var(--text) !important;
    border: 1px solid var(--border) !important;
    border-radius: var(--radius) !important;
    font-weight: 500 !important;
    transition: all 0.15s ease;
  }}
  .stButton button:hover {{ background-color: var(--surface-hover) !important; border-color: var(--border-strong) !important; }}

  /* DataFrame */
  .stDataFrame {{ border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }}
  .stDataFrame [data-testid="stTable"] {{ background: var(--surface); }}
  .stDataFrame thead th {{
    background: var(--surface) !important; color: var(--text-muted) !important;
    text-transform: uppercase; letter-spacing: 0.06em; font-size: 11px !important; font-weight: 600 !important;
    border-bottom: 1px solid var(--border) !important;
  }}
  .stDataFrame tbody td {{ font-family: 'Geist Mono', monospace !important; font-variant-numeric: tabular-nums; }}
  .stDataFrame tbody tr:hover td {{ background: var(--surface-hover) !important; }}

  /* Plotly card-ification */
  .stPlotlyChart {{
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 12px; margin-bottom: 12px; overflow: hidden;
  }}

  /* Streamlit's column wrappers — make sure they don't visually collapse */
  div[data-testid="stHorizontalBlock"] {{ gap: 12px !important; }}
  div[data-testid="stVerticalBlock"] {{ gap: 4px; }}

  /* Expanders */
  .streamlit-expanderHeader, [data-testid="stExpander"] details summary {{
    background: var(--surface) !important; border: 1px solid var(--border) !important;
    border-radius: var(--radius) !important; padding: 12px 16px !important; font-weight: 600;
  }}
  [data-testid="stExpander"] {{ border: none !important; }}

  /* Alerts -> our color palette */
  div[data-testid="stAlert"] {{ border-radius: var(--radius) !important; border: 1px solid var(--border) !important; }}

  /* --- Custom components --- */

  .hero {{
    display: flex; justify-content: space-between; align-items: flex-end;
    padding: 0 0 20px 0; border-bottom: 1px solid var(--border); margin-bottom: 24px;
    flex-wrap: wrap; gap: 12px;
  }}
  .hero > div {{ min-width: 0; }}
  .hero-title {{
    font-size: 28px; font-weight: 700; letter-spacing: -0.02em; color: var(--text); margin: 0;
    display: flex; align-items: center; gap: 12px;
  }}
  .hero-subtitle {{ color: var(--text-muted); font-size: 13px; margin-top: 4px; }}
  .hero-right {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; justify-content: flex-end; }}

  .kpi-strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 24px; }}
  .kpi-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 18px 20px; transition: border-color 0.15s ease; min-height: 96px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .kpi-card:hover {{ border-color: var(--border-strong); }}
  .kpi-label {{
    text-transform: uppercase; letter-spacing: 0.06em; font-size: 11px;
    color: var(--text-dim); font-weight: 600; margin-bottom: 8px;
  }}
  .kpi-value {{ font-family: 'Geist Mono', monospace !important; font-size: 26px; font-weight: 500; color: var(--text); font-variant-numeric: tabular-nums; line-height: 1.1; }}
  .kpi-value.small {{ font-size: 18px; font-family: 'Outfit', sans-serif !important; }}
  .kpi-delta {{ font-family: 'Geist Mono', monospace !important; font-size: 12px; color: var(--text-muted); margin-top: 6px; font-variant-numeric: tabular-nums; }}
  .kpi-delta.up {{ color: var(--success); }}
  .kpi-delta.down {{ color: var(--danger); }}

  .pill {{
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 10px; border-radius: 9999px; font-size: 11px; font-weight: 600;
    text-transform: uppercase; letter-spacing: 0.04em;
  }}
  .pill .dot {{ width: 6px; height: 6px; border-radius: 9999px; }}
  .pill.active   {{ background: rgba(59,130,246,0.15); color: #93C5FD; }} .pill.active .dot {{ background: var(--primary); }}
  .pill.success  {{ background: rgba(16,185,129,0.15); color: #6EE7B7; }} .pill.success .dot {{ background: var(--success); }}
  .pill.warning  {{ background: rgba(245,158,11,0.15); color: #FCD34D; }} .pill.warning .dot {{ background: var(--warning); }}
  .pill.danger   {{ background: rgba(239,68,68,0.15);  color: #FCA5A5; }} .pill.danger .dot {{ background: var(--danger); }}
  .pill.info     {{ background: rgba(6,182,212,0.15);  color: #67E8F9; }} .pill.info .dot {{ background: var(--info); }}
  .pill.neutral  {{ background: rgba(161,161,170,0.10);color: var(--text-muted); }} .pill.neutral .dot {{ background: var(--text-muted); }}

  .section-header {{
    display: flex; justify-content: space-between; align-items: baseline; margin: 32px 0 12px 0;
    flex-wrap: wrap; gap: 12px;
  }}
  .section-header > div {{ min-width: 0; }}
  .section-title {{ font-size: 18px; font-weight: 600; color: var(--text); margin: 0; letter-spacing: -0.01em; }}
  .section-subtitle {{ font-size: 13px; color: var(--text-muted); margin: 4px 0 0 0; }}

  .card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 20px; margin-bottom: 12px; overflow: hidden;
  }}
  .card-header {{
    display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;
    flex-wrap: wrap; gap: 8px;
  }}
  .card-title {{ font-size: 14px; font-weight: 600; color: var(--text); }}
  .card-meta {{ font-size: 12px; color: var(--text-muted); }}

  table.gt {{ width: 100%; border-collapse: collapse; font-size: 13px; table-layout: auto; }}
  /* Ensure tables can scroll horizontally if very wide */
  .card > table.gt, .stMarkdown table.gt {{ display: block; overflow-x: auto; white-space: nowrap; }}
  .card > table.gt thead, .card > table.gt tbody, .stMarkdown table.gt thead, .stMarkdown table.gt tbody {{ display: table; width: 100%; }}
  table.gt th {{
    text-align: left; padding: 10px 12px; background: var(--surface);
    color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.06em;
    font-size: 11px; font-weight: 600; border-bottom: 1px solid var(--border);
  }}
  table.gt td {{
    padding: 12px; border-bottom: 1px solid var(--border); color: var(--text);
  }}
  table.gt td.num {{ font-family: 'Geist Mono', monospace; font-variant-numeric: tabular-nums; text-align: right; }}
  table.gt tbody tr:hover {{ background: var(--surface-hover); }}
  table.gt tbody tr:last-child td {{ border-bottom: none; }}

  .grid-2 {{ display: grid; grid-template-columns: 2fr 1fr; gap: 12px; }}
  .grid-3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; }}

  .status-dot {{ width: 8px; height: 8px; border-radius: 9999px; display: inline-block; margin-right: 6px; vertical-align: middle; }}

  /* Confidence grade hero */
  .grade-hero {{
    display: grid; grid-template-columns: 180px 1fr; gap: 24px;
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
    padding: 24px; margin-bottom: 16px;
  }}
  .grade-letter-box {{
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    border-radius: var(--radius); padding: 16px;
  }}
  .grade-letter {{ font-family: 'Outfit', sans-serif; font-size: 96px; font-weight: 700; line-height: 1; letter-spacing: -0.04em; }}
  .grade-score {{ font-family: 'Geist Mono', monospace; font-size: 14px; color: var(--text-muted); margin-top: 6px; }}
  .grade-headline {{ font-size: 18px; font-weight: 600; color: var(--text); margin-bottom: 12px; line-height: 1.4; }}
  .grade-subline {{ font-size: 13px; color: var(--text-muted); margin-bottom: 16px; }}

  .grade-A {{ color: var(--success); background: rgba(16,185,129,0.08); border: 1px solid rgba(16,185,129,0.3); }}
  .grade-B {{ color: var(--info);    background: rgba(6,182,212,0.08);  border: 1px solid rgba(6,182,212,0.3); }}
  .grade-C {{ color: var(--warning); background: rgba(245,158,11,0.08); border: 1px solid rgba(245,158,11,0.3); }}
  .grade-D {{ color: #FB923C;        background: rgba(251,146,60,0.08); border: 1px solid rgba(251,146,60,0.3); }}
  .grade-F {{ color: var(--danger);  background: rgba(239,68,68,0.08);  border: 1px solid rgba(239,68,68,0.3); }}

  .check-row {{
    display: grid; grid-template-columns: 28px 1fr auto; gap: 12px; align-items: start;
    padding: 12px 0; border-bottom: 1px solid var(--border);
  }}
  .check-row:last-child {{ border-bottom: none; }}
  .check-icon {{
    width: 24px; height: 24px; border-radius: 9999px;
    display: flex; align-items: center; justify-content: center;
    font-size: 14px; font-weight: 700; flex-shrink: 0;
  }}
  .check-icon.pass {{ background: rgba(16,185,129,0.15); color: var(--success); }}
  .check-icon.fail {{ background: rgba(239,68,68,0.15); color: var(--danger); }}
  .check-icon.na   {{ background: rgba(161,161,170,0.15); color: var(--text-muted); }}
  .check-title {{ font-size: 14px; font-weight: 600; color: var(--text); margin-bottom: 4px; }}
  .check-detail {{ font-size: 13px; color: var(--text-muted); line-height: 1.5; }}
  .check-why {{ font-size: 12px; color: var(--text-dim); margin-top: 6px; font-style: italic; }}
  .check-badge {{ flex-shrink: 0; }}

  /* Big training/period stat numbers */
  .stat-big {{ font-family: 'Geist Mono', monospace; font-size: 22px; font-weight: 500; color: var(--text); font-variant-numeric: tabular-nums; }}
  .stat-label-small {{ text-transform: uppercase; letter-spacing: 0.06em; font-size: 10px; color: var(--text-dim); font-weight: 600; }}

  .period-good {{ color: var(--success); }}
  .period-bad  {{ color: var(--danger); }}
</style>
"""

# ----------------------------- plotly template ---------------------------------

PLOTLY_TEMPLATE = go.layout.Template(
    layout=dict(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Outfit, sans-serif", size=12, color=COLORS["text_muted"]),
        title=dict(font=dict(family="Outfit, sans-serif", size=14, color=COLORS["text"]), x=0.0, xanchor="left", y=0.97),
        xaxis=dict(
            gridcolor=COLORS["border"], zerolinecolor=COLORS["border"], linecolor=COLORS["border"],
            tickfont=dict(color=COLORS["text_muted"], size=11), showspikes=False,
        ),
        yaxis=dict(
            gridcolor=COLORS["border"], zerolinecolor=COLORS["border"], linecolor=COLORS["border"],
            tickfont=dict(color=COLORS["text_muted"], size=11), showspikes=False,
        ),
        colorway=CHART_SEQUENCE,
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color=COLORS["text"], size=12), orientation="h", y=1.06, x=1, xanchor="right"),
        margin=dict(l=44, r=20, t=44, b=40),
        hovermode="x unified",
        hoverlabel=dict(
            bgcolor=COLORS["surface"], bordercolor=COLORS["border"],
            font=dict(family="Geist Mono, monospace", color=COLORS["text"], size=12),
        ),
    )
)


def install_theme() -> None:
    """Call once at the top of the Streamlit app to inject CSS + register the plotly template.

    Streamlit 1.30+ strips <style> and <script> tags from `st.markdown`, even with
    `unsafe_allow_html=True`. We use `st.html` (added in 1.33) which bypasses sanitization
    and inserts the content directly into the app's DOM.
    """
    pio.templates["strategy_core_dark"] = PLOTLY_TEMPLATE
    pio.templates.default = "strategy_core_dark"
    st.html(GLOBAL_CSS)


# ----------------------------- HTML helpers ------------------------------------

def hero(title: str, subtitle: str, right_html: str = "") -> None:
    st.html(
        f"""<div class="hero">
            <div>
              <div class="hero-title">{escape(title)}</div>
              <div class="hero-subtitle">{escape(subtitle)}</div>
            </div>
            <div class="hero-right">{right_html}</div>
          </div>"""
    )


def pill(text: str, variant: str = "neutral", with_dot: bool = True) -> str:
    dot = '<span class="dot"></span>' if with_dot else ""
    return f'<span class="pill {variant}">{dot}{escape(text)}</span>'


def section(title: str, subtitle: str = "", right_html: str = "") -> None:
    st.html(
        f"""<div class="section-header">
            <div>
              <div class="section-title">{escape(title)}</div>
              {'<div class="section-subtitle">' + escape(subtitle) + '</div>' if subtitle else ''}
            </div>
            <div>{right_html}</div>
           </div>"""
    )


def kpi_strip(cards: list[dict]) -> None:
    """Render a row of KPI cards. Each card dict: {label, value, delta?, delta_dir?, value_small?}."""
    parts = []
    for c in cards:
        label = escape(str(c.get("label", "")))
        value = escape(str(c.get("value", "")))
        small = " small" if c.get("value_small") else ""
        delta = c.get("delta", "")
        delta_dir = c.get("delta_dir", "")
        delta_html = ""
        if delta:
            delta_class = ""
            if delta_dir == "up":
                delta_class = " up"
            elif delta_dir == "down":
                delta_class = " down"
            delta_html = f'<div class="kpi-delta{delta_class}">{escape(str(delta))}</div>'
        parts.append(
            f'<div class="kpi-card"><div class="kpi-label">{label}</div>'
            f'<div class="kpi-value{small}">{value}</div>{delta_html}</div>'
        )
    st.html(f'<div class="kpi-strip">{"".join(parts)}</div>')


def build_table_html(headers: list[str], rows: list[list[str]], numeric_cols: set[int] | None = None) -> str:
    """Build a styled HTML table as a string. Cells may contain raw HTML (pill helpers OK)."""
    numeric_cols = numeric_cols or set()
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body_rows = []
    for r in rows:
        cells = []
        for i, c in enumerate(r):
            cls = ' class="num"' if i in numeric_cols else ""
            cells.append(f"<td{cls}>{c}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    return f'<table class="gt"><thead><tr>{head}</tr></thead><tbody>{"".join(body_rows)}</tbody></table>'


def html_table(headers: list[str], rows: list[list[str]], numeric_cols: set[int] | None = None) -> None:
    """Render a styled HTML table (single self-contained st.html call)."""
    st.html(build_table_html(headers, rows, numeric_cols))


def render_card(title: str = "", meta: str = "", body_html: str = "") -> None:
    """Render a single self-contained card (header + body) in one st.html call.

    `body_html` is rendered raw inside the card. Use `build_table_html(...)` or other
    string-returning helpers to compose it.
    """
    header = ""
    if title or meta:
        header = (
            f'<div class="card-header"><div class="card-title">{escape(title)}</div>'
            f'<div class="card-meta">{escape(meta)}</div></div>'
        )
    st.html(f'<div class="card">{header}{body_html}</div>')


def render_grade_hero(letter: str, score: int, headline: str, subline: str, checks_html: str) -> None:
    """Render the big confidence-grade hero block.

    `checks_html` is the rendered list of check rows (use build_check_rows()).
    """
    st.html(
        f"""<div class="grade-hero">
          <div class="grade-letter-box grade-{letter}">
            <div class="grade-letter">{escape(letter)}</div>
            <div class="grade-score">{score}/100</div>
          </div>
          <div>
            <div class="grade-headline">{escape(headline)}</div>
            <div class="grade-subline">{escape(subline)}</div>
            <div>{checks_html}</div>
          </div>
        </div>"""
    )


def build_check_rows(checks: list) -> str:
    """Build HTML for a list of grade checks. Each check is a dict-like with keys
    title, passed, detail, why_it_matters."""
    parts = []
    for c in checks:
        passed = c.get("passed") if isinstance(c, dict) else c.passed
        title = c.get("title") if isinstance(c, dict) else c.title
        detail = c.get("detail") if isinstance(c, dict) else c.detail
        why = (c.get("why_it_matters") if isinstance(c, dict) else c.why_it_matters) or ""
        if passed is True:
            icon_cls, icon_char, badge = "pass", "✓", pill("pass", "success", with_dot=False)
        elif passed is False:
            icon_cls, icon_char, badge = "fail", "✕", pill("fail", "danger", with_dot=False)
        else:
            icon_cls, icon_char, badge = "na", "—", pill("not measured", "neutral", with_dot=False)
        parts.append(
            f"""<div class="check-row">
              <div class="check-icon {icon_cls}">{icon_char}</div>
              <div>
                <div class="check-title">{escape(title)}</div>
                <div class="check-detail">{escape(detail)}</div>
                <div class="check-why">Why this matters: {escape(why)}</div>
              </div>
              <div class="check-badge">{badge}</div>
            </div>"""
        )
    return "".join(parts)
