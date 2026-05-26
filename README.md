# TradeHub

Unified workspace for two independent paper-trading projects. Each project runs
as its own process on its own port. They share nothing at runtime (different
broker SDKs, different journals, different configs).

## Layout

```
TradeHub/
├── shell/              Flask landing page  (port 5050)
├── ai_trade_bot/       Verbatim copy of AITradeBot_core  (port 5051)
├── market_agents/      Verbatim copy of MarketAgents/trading_agents (+ new dashboard)  (port 5052)
├── strategy/           Strategy Lab — Streamlit cockpit  (port 5053)
├── options_bot/        Regime-based options paper trader — Streamlit cockpit  (port 5054)
├── requirements.txt    Union of all projects' deps (Alpaca SDKs coexist)
├── start_tradehub.ps1  Starts all servers as hidden background processes
└── stop_tradehub.ps1   Kills anything listening on 5050/5051/5052/5053/5054
```

## Daily use

```powershell
# Start everything
powershell -ExecutionPolicy Bypass -File start_tradehub.ps1

# Open the shell — it links out to the two project dashboards in new tabs
start http://127.0.0.1:5050

# Stop everything
powershell -ExecutionPolicy Bypass -File stop_tradehub.ps1
```

## Trading is driven by Windows Task Scheduler

The dashboards are **read-only viewers**. Orders are placed by these scheduled
tasks running the project scripts directly:

| Task | When | Script |
|---|---|---|
| `MarketAgents_PaperOpen`  | weekdays 8:35 CT | `market_agents/run_paper_open.py` |
| `MarketAgents_PaperClose` | weekdays 2:55 CT | `market_agents/run_paper_close.py` |
| `AITradeBot_WeeklyPnL`    | Fridays 4:00 PM  | `ai_trade_bot/ci/weekly_summary_task.py` |
| `OptionsBot_Engine`       | continuous (RTH) | `options_bot/python -m options_bot.main` |

The `options_bot` engine is a long-running process (not a one-shot script): it
scans every 5 min and manages positions every 1 min during RTH. Run it from a
persistent Scheduler task with "If the task is already running, do not start a
new instance", or under a process supervisor of your choice.

## Isolation invariants (do not violate)

- Each project (`ai_trade_bot/`, `market_agents/`, `strategy/`, `options_bot/`)
  keeps its own `.env`, configs, DB files, logs, and code. Don't refactor across
  the boundary.
- `alpaca-trade-api` (ai_trade_bot) and `alpaca-py` (market_agents, options_bot)
  are **different packages** and must both stay installed. They don't conflict.
- The shell never proxies, embeds, or imports any project. It only ships URLs.
- `options_bot` enforces `TRADING_MODE=paper` at import time via a structural
  guard in `options_bot/settings.py`. Do not relax it.

## Adding another project later

1. Drop it in at `TradeHub/<new_project>/`.
2. If it has a dashboard, run it on the next free port (5055+) — Flask via
   `python -m <its_dashboard_module>`, Streamlit via the inline pattern used for
   `strategy_lab` / `options_bot` in `start_tradehub.ps1`.
3. Append an entry to `APPS` in `shell/app.py` (id, name, url, accent color, logo).
4. Add a startup block to `start_tradehub.ps1` and the port to `stop_tradehub.ps1`.
