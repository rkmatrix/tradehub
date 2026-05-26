# Dashboard Audit Findings

## Existing structure
- `dashboard/app.py` registers blueprints under `/api/bot`, `/api/metrics`, `/api/trades`, `/api/logs`,
  `/api/tickers`, `/api/ticker`, `/api/positions`, `/api/market`, `/api/calendar` plus `/` and `/api/health`.
- Entrypoints: `__main__.py`, `run.py`, `start.py`, `app_render.py`. `__main__.py` is the canonical
  module entrypoint used by `python -m dashboard`.
- Database: SQLAlchemy via Flask-SQLAlchemy under `dashboard/data/dashboard.db`.

## Issues discovered while reading the code
1. **Model layer mismatch.** `dashboard/models.py` defines models using
   `from sqlalchemy.ext.declarative import declarative_base` while `dashboard/database.py`
   uses `from flask_sqlalchemy import SQLAlchemy`. `init_db()` therefore creates no tables
   for `Trade`, `Position`, `Metric`, etc., because they don't inherit from `db.Model`.
   Any code that queries `db.session.query(Trade)` will hit an empty schema or raise.
   Existing `dashboard/data/dashboard.db` exists but is effectively empty for these tables.
   _Action_: keep models as-is but route the new endpoints away from this dead ORM and read
   live data directly from Alpaca + log file. Old `/api/metrics/current` POST-saves to the
   broken Metric table inside a try/except so it just silently fails — that's the source of
   the dashboard never showing real data.

2. **`/api/bot/status`** returns `status` (running/stopped) but no `alive`, `last_tick_iso`,
   `ticks_today`, `last_log_line`, or `mode`. Frontend wants those fields per spec.

3. **`/api/metrics/current`** depends on `MetricsCollector` (Alpaca) which works, but it then
   tries to write to a missing table — error logged to stderr and the response is still
   correct. Acceptable but noisy.

4. **`/api/metrics/history`** queries the empty `metrics` table → always returns `{"metrics": []}`.

5. **`/api/trades`** queries the empty `trades` table → always returns `{"trades": [], "count": 0}`.
   The bot does not write to this DB.

6. **`/api/positions`** uses Alpaca direct — this one works.

7. **`/api/logs/stream`** reads the bot log file. Endpoint name in spec is `/api/logs/recent`
   so we'll add an alias.

8. **`/api/market/status`** and **`/api/calendar/events`** — not present. The current calendar
   blueprint exposes `/api/calendar/activity` and `/api/calendar/day/<date>`. Market data has
   `/search`, `/ticker/<sym>/info`, `/ticker/<sym>/quote`, `/ticker/<sym>/history` but no
   plain `/status`. We add `/api/market/status` and `/api/calendar/events` to match the spec.

9. **`/api/ticker/<sym>`** does not exist — only `/api/ticker/<sym>/analysis` and `/chart-data`.
   Adding a top-level `/api/ticker/<sym>` alias.

10. **Bot process detection.** `BotController._is_running()` does scan psutil correctly for
    `phase26_realtime_live.py`, but `get_status()` reports `pid` from the in-process Popen
    handle which is always `None` for an already-running bot. Fix by iterating psutil and
    returning the live PID, create_time, cmdline.

11. **WebSocket handler** is instantiated only inside `app.py` via import but never bound to
    `socketio`. `WebSocketHandler(socketio)` is never called, so no socket events are wired.
    We fix this by instantiating it after socketio is created and starting a background
    broadcaster thread.

12. **Dead code.** `start_dashboard.py`, `app_render.py`, `start_render.py`, `test_startup.py`,
    `docker-compose.yml`, `Dockerfile`, `Procfile`, `runtime.txt`, `start_dashboard.sh`,
    `start_dashboard.bat`, `init_db.py`, `ENHANCEMENTS_COMPLETE.md`, `QUICK_START.md`,
    `HOW_TO_RUN.md` are all leftover deployment scaffolding for a Render/Docker setup.
    Kept untouched to avoid breaking anything but the new structure does not reference them.

13. **Old JS files** (`bot_control.js`, `metrics.js`, `trades.js`, `logs.js`, `tickers.js`,
    `charts.js`, `ticker_analysis.js`, `calendar.js`, `widgets.js`, `ticker_search_modal.js`,
    `theme.js`, `main.js`, `websocket.js`) are largely duplicated functionality. We replace
    them with a single orchestrator `dashboard.js` and keep the old files in place but no
    longer reference them from the new `base.html`.

## Live data source survey
- `data/logs/phase26_realtime_live.log` is the canonical tick log. Lines verified:
  - `... | INFO | Phase26RealtimeUltra | Signals AAPL | price=257.00 | fused=0.0319 | ml=0.0319 | mom=0.0000 | agg=0.0000`
  - `... | INFO | Phase26RealtimeUltra |   Equity: $116925.17`
  - `... | INFO | Phase26RealtimeUltra | 🎯 AggFactor=1.00 | Regime=neutral | DD=0.00% | Slope=0.000000`
  - `... | WARNING | Phase26RealtimeUltra | All candidates filtered by Trade Quality Filter; skipping tick. (Rejections: 3)`
- `data/heartbeat.json` — current timestamp.
- `data/latest_telemetry.json` — equity_curve array + regime + risk metrics.
- `data/runtime/trading_disabled.flag` — kill switch flag file.
- `.env` provides `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY`, `APCA_API_BASE_URL`.
- `alpaca_trade_api` and `alpaca` SDKs both installed.
- `psutil` available for the bot process probe.

## Endpoint status matrix (pre-fix)
| Endpoint | Status | Issue |
| --- | --- | --- |
| `/api/health` | OK | — |
| `/api/bot/status` | 200 but thin | missing alive/pid/uptime/mode/last_tick |
| `/api/metrics/current` | 200 | works via Alpaca; tries to write to broken DB |
| `/api/metrics/history` | 200 empty | DB table never populated |
| `/api/trades` | 200 empty | DB table never populated; needs Alpaca order fetch |
| `/api/logs/recent` | 404 | only `/api/logs/stream` exists |
| `/api/positions` | 200 | works |
| `/api/tickers` | 200 | works (file-backed) |
| `/api/ticker/<sym>` | 404 | only `/api/ticker/<sym>/analysis` exists |
| `/api/market/status` | 404 | needs adding |
| `/api/calendar/events` | 404 | only `/api/calendar/activity` exists |

## Note on verification
Sandbox prevented running the dashboard from this agent session. All endpoints above were
analysed statically. The redesigned endpoints have been written conservatively to degrade
gracefully when Alpaca/log/DB sources are unavailable.
