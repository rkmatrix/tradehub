# TradeHub — Deployment Notes (Render)

TradeHub was designed to run **locally** on Windows, with Windows Task
Scheduler placing the actual orders. Render hosts the **dashboards** so they
can be viewed from anywhere; orders continue to be placed from the local
Windows machine.

## What deploys cleanly on Render

| Component | Render service type | Notes |
|---|---|---|
| `shell/` | Web Service (free) | Defined in `render.yaml`. Renders the 4-tile landing page. |
| `ai_trade_bot/dashboard/` | Web Service | Flask + SocketIO. Needs Alpaca paper creds + a way to reach the bot's SQLite (currently local-only). |
| `strategy/dashboard/` | Web Service (Streamlit) | `streamlit run … --server.port=$PORT --server.address=0.0.0.0 --server.headless=true` |
| `options_bot/dashboard/` | Web Service (Streamlit) | Same Streamlit invocation as above. |

## What does NOT deploy cleanly

| Component | Why | Workaround |
|---|---|---|
| `options_bot` engine (continuous 5-min scanner) | Render free tier sleeps web services after 15 min idle; Background Workers are paid only. | Keep running on local Windows via Task Scheduler. |
| `market_agents` paper open/close scripts | Not a server — one-shot scripts. | Render Cron Job (paid) or keep on Task Scheduler. |
| `ai_trade_bot` `AITradeBot_WeeklyPnL` task | Same — one-shot weekly script. | Render Cron Job or keep on Task Scheduler. |
| The 4 dashboards reading **local** SQLite journals | Render services don't share a filesystem with the local Windows host. | Either: (a) only view dashboards locally; or (b) sync journals to S3/Postgres and refactor adapters. |

## Step-by-step: first deploy (shell only)

1. **Create the GitHub repo** at https://github.com/new
   - Name: `tradehub`
   - Visibility: your choice (private recommended — this is your live trading config)
   - Do **not** initialize with README/.gitignore/license (we already have them)

2. **Push from this machine** (done by Claude during initial setup).

3. **Render setup**
   - Sign in at https://dashboard.render.com
   - **New → Blueprint**
   - Connect your GitHub account, pick `rkmatrix/tradehub`
   - Render detects `render.yaml`, click **Apply**
   - Wait ~2 min for the build to finish

4. **Verify**
   - Open the assigned URL (e.g. `https://tradehub-shell.onrender.com`)
   - Home page should load with 4 tiles, each showing "offline" (expected — only the shell is deployed)
   - `/healthz` should return `{"ok": true, "service": "tradehub_shell"}`

## Adding a bot dashboard later

1. In Render: **New → Web Service** → same repo
2. **Root Directory**: e.g. `strategy` (or `options_bot`, `ai_trade_bot/dashboard`)
3. **Build**: `pip install -r ../requirements.txt`
4. **Start**: e.g. for Streamlit:
   ```
   streamlit run dashboard/app.py \
     --server.port=$PORT \
     --server.address=0.0.0.0 \
     --server.headless=true \
     --server.enableCORS=false \
     --server.enableXsrfProtection=false
   ```
5. Add env vars:
   - `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY` (paper creds)
   - `ALPACA_API_BASE_URL=https://paper-api.alpaca.markets`
6. Once deployed, copy that service's public URL into the shell's `*_URL`
   env var (Settings → Environment on the `tradehub-shell` service) and
   redeploy the shell.

## Secrets

`.env` files are gitignored — they stay on your local machine. On Render, put
the same values in each service's Environment tab. Each project's `.env.example`
(committed) lists the required variable names.
