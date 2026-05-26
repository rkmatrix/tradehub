# SPY 30-day Paper Drift Calibration — Status & Operator Notes

**Status as of 2026-05-21 12:00 ET (Thursday):** ✅ **Calibration is LIVE on Alpaca paper.**

- Session: `spy_calibration_30d` (1/30 cycles complete)
- First trade: 135 SPY shares filled at $99,873 basis
- Account: $116,866 total equity ($16,437 cash + SPY position + pre-existing MSFT/TSLA)
- Daily ticks scheduled: Windows Task `StrategyCore_SPY_Calibration_Daily` runs **16:00 CT** every day
- Next tick: tonight ~16:00 CT (= 21:00 UTC during EDT)
- Calibration completes around **2026-06-20** (30 trading days from start)

---

## What was set up (already done for you)

1. **Copied `.env`** from `C:\Projects\trading\AITradeBot_core\` to `C:\Projects\trading\Strategy\` (gitignored).
2. **Wired `python-dotenv`** so the CLI + dashboard auto-load `.env`.
3. **Updated `AlpacaConfig`** to accept both `APCA_API_KEY_ID/SECRET_KEY` (Alpaca's canonical) and `ALPACA_API_KEY/SECRET` (our aliases).
4. **Safety guard**: `AlpacaConfig.from_env()` refuses to construct if `APCA_API_BASE_URL` doesn't contain "paper" — no accidental live trading.
5. **Account-isolation logic**: the session records baseline equity + pre-existing non-universe positions at init, then subtracts their drift from session metrics every cycle. So **AITradeBot_core's MSFT/TSLA positions don't contaminate our SPY drift measurement**.
6. **Engine rebasing**: the engine's full 2024→today historical run is rebased so session day-0 = `initial_capital` (= $100K), and target shares are scaled proportionally (engine's 193 SPY shares → session's 135 SPY shares, both representing 100% target weight on $100K notional).
7. **First tick placed**: 135 SPY shares bought live on Alpaca paper. Drift ~0 bps (filled at near snapshot close).
8. **Windows Scheduled Task** registered to auto-run `paper-tick` every day at 16:00 CT.

---

## ⚠️ IMPORTANT: AITradeBot_core sharing the account

The Alpaca paper account is **shared** with `C:\Projects\trading\AITradeBot_core\`. That project has:
- 0.64 MSFT + 0.72 TSLA already in the account (~$567)
- It may also be running its own trading cycles

**For cleanest calibration**, you should **pause AITradeBot_core** for the next 30 days. Our session math subtracts the value of pre-existing MSFT/TSLA positions from drift, but if AITradeBot_core opens NEW positions or changes those holdings, account-wide cash gets consumed and our session drift becomes noisy.

If you can't pause it, calibration will still complete, but:
- The dashboard will show `external_value_change_usd` per cycle — watch this column.
- Median drift estimates will be wider than they would be on a dedicated paper account.
- **Best alternative**: create a SECOND Alpaca paper account at <https://alpaca.markets> just for Strategy Core, swap its keys into `.env`, and re-init the session.

---

## Your daily action: nothing (Task Scheduler handles it)

The scheduled task is `StrategyCore_SPY_Calibration_Daily`, set to run `scripts/run_daily_tick.bat` at 16:00 CT.

To verify it's working:
```powershell
Get-ScheduledTask -TaskName "StrategyCore_SPY_Calibration_Daily" | Get-ScheduledTaskInfo
# Should show LastRunTime updating after each scheduled run, and LastTaskResult = 0
```

Logs go to `C:\Projects\trading\Strategy\logs\daily_tick.log` (appended each run).

If you need to run a tick manually (e.g., to skip ahead or after a missed day):
```powershell
.\.venv\Scripts\trade --mode paper-tick --session-id spy_calibration_30d
```

If you need to **pause** the calibration:
```powershell
Disable-ScheduledTask -TaskName "StrategyCore_SPY_Calibration_Daily"
# Re-enable later with Enable-ScheduledTask
```

If you need to **delete** it (e.g., to reschedule for a different time):
```powershell
Unregister-ScheduledTask -TaskName "StrategyCore_SPY_Calibration_Daily" -Confirm:$false
```

---

## View progress

```powershell
# Compact CLI status
.\.venv\Scripts\trade --mode paper-status

# Full dashboard at http://localhost:8501
.\.venv\Scripts\trade --mode dashboard
```

The dashboard reads `paper_sessions/spy_calibration_30d.json` and the Alpaca account on each refresh. Auto-refresh every 60s.

---

## When calibration completes (~2026-06-20)

1. Dashboard KPI strip switches to ✅ completed with suggested threshold:
   > Calibration **complete**. Suggested reconciliation threshold: `X.XX bps` (= 2× median).
2. Copy that number — this is your `--baseline-drift-bps` for every candidate strategy evaluation.
3. To start a candidate-strategy 90-day paper run:
   ```powershell
   .\.venv\Scripts\trade --mode paper-init --strategy momentum_12_1 `
       --days 90 --kind candidate_evaluation `
       --session-id momentum_90d --initial-capital 100000 --start 2010-01-01
   # Then add a second Task Scheduler entry for it, or just reuse the same .bat
   # with a different --session-id arg.
   ```
4. After the 90-day run finishes, evaluate eligibility:
   ```powershell
   .\.venv\Scripts\trade --mode evaluate --strategy momentum_12_1 `
       --start 2014-01-01 --end <today> `
       --train-years 5 --test-years 1 --step-years 1 `
       --paper-drift-bps <momentum drift from the 90-day> `
       --baseline-drift-bps <X.XX from SPY 30-day>
   ```
5. If `eligibility.json` shows `passed: true`, the `require_eligibility_for_live(path)` gate will permit live capital. Until then, the gate refuses.

---

## Troubleshooting

**Cycle exit code ≠ 0** in `logs\daily_tick.log`:
- yfinance rate limit / network → re-run manually
- Alpaca API outage → wait and re-run
- Session inactive → check status with `paper-status`

**Drift > 100 bps consistently**:
- Likely cause: AITradeBot_core moving positions. Check `external_value_change_usd` in the dashboard's cycle log.
- Other cause: snapshot end_date mismatch with Alpaca's quote — usually self-corrects next day.

**SPY position changes unexpectedly**:
- Check Alpaca dashboard for orders you didn't authorize. Both projects use the same keys.
- Each `paper-tick` reconciles SPY shares to session target, so if some external action moves SPY shares, the next tick will rebalance.

**Task Scheduler shows LastTaskResult ≠ 0**:
- Open `logs\daily_tick.log` and look for the latest `=== Tick at ... ===` block.
- Common: working directory wrong (re-register the task with `Start in` set to the project root).

---

## Reference

- Plan: `C:\Users\rkmat\.claude\plans\i-want-you-to-reactive-melody.md`
- Session state: `paper_sessions/spy_calibration_30d.json`
- Cycle log: `paper_sessions/spy_calibration_30d.log.jsonl`
- Daily-tick logs: `logs/daily_tick.log`
- Build progress: `BUILD_PROGRESS.md`
- README with full CLI reference: `README.md`
