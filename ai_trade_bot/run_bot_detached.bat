@echo off
REM ============================================================
REM AITradeBot - detached runner for Task Scheduler
REM Outer restart loop: relaunches the bot if it ever exits
REM (e.g. after its internal 50-restart cap), so the paper
REM trading session survives unattended until manually stopped.
REM ============================================================
cd /d "%~dp0"
set PY="C:\Users\rkmat\AppData\Local\Programs\Python\Python311\python.exe"

:loop
echo [%date% %time%] launching bot >> data\logs\bootstrap.log
%PY% runner\phase26_realtime_live.py >> data\logs\bootstrap.log 2>&1
echo [%date% %time%] bot exited with code %errorlevel% - restarting in 30s >> data\logs\bootstrap.log
timeout /t 30 /nobreak >nul
goto loop
