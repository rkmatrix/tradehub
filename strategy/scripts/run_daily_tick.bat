@echo off
REM Daily paper-tick runner — runs ALL active paper sessions near US market close.
REM Logs go to logs/daily_tick.log.
REM
REM SHUTDOWN RESILIENCE:
REM   Windows Task Scheduler task has StartWhenAvailable=true, so if your PC was
REM   off at 17:00 CT, the tick runs automatically when you next log in that day.
REM   For multiple missed days, run this script manually once per missed trading day.
REM
REM TradeHub note:
REM   This copy invokes the strategy via `python -m strategy_core.cli.trade`
REM   instead of the old `.venv\Scripts\trade.exe` because TradeHub uses the
REM   system Python with no project-local venv. The CLI entry point is the same
REM   (strategy_core.cli.trade:main).
REM
REM Sessions currently active:
REM   spy_calibration_30d       — SPY buy-and-hold drift baseline (30 days)
REM   riskparity_vt_paper_30d   — risk_parity_3a_voltarget candidate evaluation (30 days)

setlocal
set PYTHON="C:\Users\rkmat\AppData\Local\Programs\Python\Python311\python.exe"
cd /d "C:\Projects\trading\TradeHub\strategy"
if not exist logs mkdir logs

set TIMESTAMP=%date% %time%
echo. >> logs\daily_tick.log
echo === Tick at %TIMESTAMP% === >> logs\daily_tick.log

echo -- SPY calibration baseline -- >> logs\daily_tick.log
%PYTHON% -m strategy_core.cli.trade --mode paper-tick --session-id spy_calibration_30d >> logs\daily_tick.log 2>&1
echo SPY baseline exit: %errorlevel% >> logs\daily_tick.log

echo -- risk_parity_3a_voltarget candidate -- >> logs\daily_tick.log
%PYTHON% -m strategy_core.cli.trade --mode paper-tick --session-id riskparity_vt_paper_30d >> logs\daily_tick.log 2>&1
set EXITCODE=%errorlevel%
echo Risk parity VT exit: %EXITCODE% >> logs\daily_tick.log

exit /b %EXITCODE%
