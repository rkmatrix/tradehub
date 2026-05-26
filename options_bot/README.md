# Options Trading Bot — Paper Trading

A regime-based options trading bot for US equity options. **Paper money only** — live trading is structurally blocked in this phase.

The bot reads the market every 5 minutes, decides whether each name in your watchlist is in a regime worth trading (low IV trending, high IV ranging, or high IV pre-earnings), builds the matching strategy (debit vertical, iron condor, or long straddle), runs it through risk checks, and submits it as a paper-money order on Alpaca. A separate dashboard shows you what it's doing.

---

## 🚀 First-time setup (10 minutes)

### Step 1 — Sign up for Alpaca paper trading (free, no credit card)

1. Go to **https://alpaca.markets/** and click "Sign up"
2. After confirming your email, go to **https://app.alpaca.markets/paper/dashboard/overview**
3. On the right side under "Your API Keys", click **"Generate New Keys"**
4. Save both the **API Key ID** and the **Secret Key** — you'll only see the secret once
5. While you're here, scroll down and click **"Enable Options Trading"** if it's not already enabled. Select **Level 3** (multi-leg spreads — needed for iron condors)

### Step 2 — Sign up for Finnhub (free, optional but recommended)

The bot uses Finnhub for earnings dates. Without it, the long-straddle (earnings volatility) strategy won't fire — the other two strategies still work.

1. Go to **https://finnhub.io/register** and sign up
2. Copy your API key from the dashboard

### Step 3 — Configure the bot

In PowerShell, from the project root (`C:\Projects\trading\OptionTrading`):

```powershell
Copy-Item .env.example .env
notepad .env
```

Paste your keys into the relevant lines:

```
ALPACA_API_KEY=PK...your_key_id_here...
ALPACA_API_SECRET=...your_secret_here...
FINNHUB_API_KEY=...your_finnhub_key_here...
```

Save and close.

### Step 4 — Install dependencies

```powershell
python -m pip install -e ".[dev,dashboard]"
```

This installs the bot, the test suite, and the dashboard in one go.

### Step 5 — Verify everything

```powershell
.\scripts\check_setup.ps1
```

You should see six green check marks. If anything is red or yellow, the output tells you exactly what to fix.

---

## ▶️ Daily use

Open **two PowerShell windows** in the project folder.

### Window 1 — the bot

```powershell
.\scripts\run_bot.ps1
```

Leave this running. It scans the market every 5 minutes during regular trading hours (09:30 – 16:00 ET) and manages open positions every minute. Outside market hours it still runs but most decisions will be "skip" with a clear reason — that's normal.

### Window 2 — the dashboard

```powershell
.\scripts\run_dashboard.ps1
```

This opens **http://localhost:8501** in your browser. The dashboard auto-refreshes every 30 seconds.

Press **Ctrl-C** in either window to stop. Stopping the dashboard doesn't affect the bot, and vice versa — they're independent.

---

## 📊 What the dashboard shows

Five tabs:

| Tab | What you see |
|---|---|
| **Overview** | Equity curve, drawdown, decision-volume chart for the last 24h |
| **Open Positions** | Every position the bot has open, with Greeks, expiry, max loss, and the rationale text it wrote when entering |
| **Closed Trades** | Every closed trade with realized P&L and the exit reason (50% profit / 200% loss / 21 DTE / etc.) |
| **Decision Log** | Audit trail — every regime scan, entry, exit, and skip, with the reason. Filterable by action. This is the source of truth for "why did the bot do that?" |
| **Regimes** | Latest regime classification per symbol (low IV trending? high IV ranging? earnings coming?). Color-coded with a legend. |
| **By Strategy** | Win rate, profit factor, avg win/loss, total P&L broken down by strategy family |

A status indicator in the sidebar tells you whether the bot has logged a decision recently (🟢 live, 🟡 stale, 🔴 offline).

---

## 🧠 What the bot will do

For each name in your watchlist (default: SPY, QQQ, IWM, AAPL, MSFT, NVDA — change in `config.yaml`):

1. **Classify regime** from ADX (trend strength), 20-EMA slope (direction), IV rank (where current IV sits in its 1-year range), realized-vol/implied-vol ratio, and earnings proximity.
2. **Route to a strategy** based on regime:
   - 🟢 **Low IV + trending** → debit vertical (bull call or bear put)
   - 🔵 **High IV + ranging** → iron condor (sell premium symmetrically)
   - 🟠 **High IV + earnings ≤ 7d** → long straddle (bet on a big move)
   - ⚪ **Anything else** → stand down
3. **Build the spread** by picking strikes at the configured deltas (0.20 for condor shorts, 0.45 for vertical longs, ATM for straddles).
4. **Run pre-trade checks**: OI ≥ 500, daily volume ≥ 100, spread ≤ 5% of mid, max loss ≤ 2% of equity, position size capped at 0.5× Kelly, concentration ≤ 25% per strategy / ≤ 15% per symbol.
5. **Check portfolio Greek limits**: refuses to enter if it would push portfolio delta past 0.30 × (equity/SPY price) or vega past 0.5% of equity per vol point.
6. **Submit** the order as an Alpaca multi-leg combo order.
7. **Manage** open positions every minute: closes at 50% profit (credit) / 100% gain (debit) / 50% loss / 21 DTE / morning after earnings, whichever fires first.

Every decision — entry, skip, exit, with full context — is logged to `data/options_bot.db`. You can replay any decision from that table.

---

## 🛡️ Safety: paper-only is structural

This isn't a feature flag. Three layers refuse anything but paper:

1. `Settings()` raises `LiveTradingBlockedError` if `TRADING_MODE` is anything other than `paper` (it's loaded at startup from `.env`).
2. The Alpaca adapter validates its base URL contains a paper/sandbox marker before constructing.
3. The same check runs again right before each `place_order` call.

There is **no** code path that can route a real-money order in this project phase. If you ever try to point it at a live endpoint, it will raise and stop.

---

## ❓ FAQ / what to expect

**"It's been 10 minutes and nothing has happened on the dashboard."**
That's normal outside market hours, or during a regime that doesn't match any of the three strategies. Check the **Decision Log** tab and filter by `skip` — you'll see every regime evaluation and the reason it didn't enter. Most names will be in `low_iv_ranging` (which we don't trade) or `indeterminate` most of the time. That's by design — the bot is patient.

**"The dashboard says 🔴 offline."**
The bot hasn't logged a decision in over an hour. Check that the bot window is still running and didn't crash. The bot logs to stdout — scroll up in that window.

**"How do I change which symbols it watches?"**
Edit `config.yaml` → `universe:` and restart the bot. You can also disable a strategy by setting `enabled: false` under `strategies:`.

**"How do I make it more / less aggressive?"**
In `config.yaml` under `risk:`, the key numbers are:
- `per_trade_max_loss_pct` (default 0.02 = 2% of equity per trade)
- `kelly_fraction_cap` (default 0.5 = half-Kelly; lower = more conservative)
- `conviction.min_entry_threshold` (default 0.65 = only enter trades you're at least 65% confident in)

**"It opened a trade I don't understand."**
Look at the dashboard's **Open Positions** tab. The `rationale` column has a human-readable explanation of why the bot chose those strikes, what the breakevens are, and at what price it'll close. `docs/strategy_explainers.md` has plain-English walkthroughs of every strategy.

**"Can I run a backtest?"**
Not in this phase. The architecture supports it (`data/historical.py` has the protocol sketched out) but no replay harness is implemented yet. For now, paper trading IS the test.

**"Daylight saving time?"**
The bot doesn't gate on market hours — it scans on a fixed cadence. During market hours you get fresh data; outside, you get stale/empty chains and most decisions skip. So DST doesn't break anything; it just shifts the window where decisions look "real".

---

## 🛠️ Project layout (for the curious)

```
options_bot/
  brokers/       Adapter contract + Alpaca paper + IBKR/Tastytrade skeletons
  data/          Black-Scholes pricing, Greeks, brentq IV solver, earnings calendar
  regime/        ADX, EMA, realized vol, IV rank (with realized-vol bootstrap), classifier
  risk/          Pre-trade gates, Kelly-capped sizing, portfolio Greek limits, circuit breakers
  strategies/    Iron condor (premium), debit vertical (directional), long straddle (event)
  engine/        Async scheduler, regime→strategy router, order executor
  observability/ Structured JSON logging, performance metrics
  persistence/   SQLite schema + helpers
dashboard/       Streamlit dashboard reading from the SQLite log
scripts/         PowerShell launchers + setup checker
tests/           53 tests; pytest passes clean, mypy --strict clean, ruff clean
docs/strategy_explainers.md   Plain-English walkthroughs of each strategy
config.yaml      Universe, risk caps, strategy params
.env.example     Environment template
simulate.py      One-session runner (used by the smoke-test script)
```

## 🧪 Running the tests

```powershell
python -m pytest          # 53 tests
python -m mypy --strict options_bot/
python -m ruff check .
```

---

## 🎯 What I'd do today

1. Run `.\scripts\check_setup.ps1` to verify your keys.
2. Run `.\scripts\smoke_test.ps1` for a one-tick smoke test against Alpaca paper.
3. Start `.\scripts\run_bot.ps1` and `.\scripts\run_dashboard.ps1` in two windows.
4. Open the dashboard, click around the tabs to see what's there, and let the bot run during the next US market session (09:30 – 16:00 ET).
5. Read `docs/strategy_explainers.md` while you wait — it's the mentor doc for the three strategies.

Questions, problems, or "the bot did X and I don't understand why" — open the Decision Log tab and find the row for that symbol at that time. The `reason` field is the answer.
