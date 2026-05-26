# Start all TradeHub services.
# Each runs in its own hidden window so closing one doesn't kill the others.
#
#   shell           : http://127.0.0.1:5050  (landing)
#   ai_trade_bot    : http://127.0.0.1:5051  (Flask+SocketIO cockpit)
#   market_agents   : http://127.0.0.1:5052  (read-only cockpit)
#   strategy_lab    : http://127.0.0.1:5053  (Streamlit cockpit)
#   options_bot     : http://127.0.0.1:5054  (Streamlit cockpit)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File start_tradehub.ps1
#
# To stop everything: stop_tradehub.ps1

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Python = "C:\Users\rkmat\AppData\Local\Programs\Python\Python311\python.exe"
$LogDir = Join-Path $Root "shell\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Stop-Port($port) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        $pid_ = $c.OwningProcess
        try {
            $p = Get-Process -Id $pid_ -ErrorAction Stop
            Write-Host "  killing PID $pid_ ($($p.ProcessName)) on :$port"
            Stop-Process -Id $pid_ -Force
        } catch {}
    }
}

function Start-Service-($name, $workDir, $module, $port, $extraEnv = @{}) {
    Write-Host "Starting $name on :$port ..." -ForegroundColor Cyan
    Stop-Port $port

    $envFragments = @("`$env:PORT='$port'")
    foreach ($k in $extraEnv.Keys) { $envFragments += "`$env:$k='$($extraEnv[$k])'" }

    $logFile = Join-Path $LogDir ("{0}.log" -f $name)
    $envSetup = ($envFragments -join "; ")
    # Use Start-Process with -WindowStyle Hidden so the service runs detached.
    $args = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-Command",
        "Set-Location '$workDir'; $envSetup; & '$Python' -m $module *>> '$logFile'"
    )
    $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $args -WindowStyle Hidden -PassThru
    Write-Host "  PID $($proc.Id), log: $logFile" -ForegroundColor Gray
}

# Order matters only for clarity; all 4 run independently.
Start-Service- -name "ai_trade_bot"  -workDir (Join-Path $Root "ai_trade_bot")  -module "dashboard" -port 5051
Start-Service- -name "market_agents" -workDir (Join-Path $Root "market_agents") -module "dashboard" -port 5052

# strategy_lab is Streamlit, not a `python -m module` Flask app — start it inline.
Write-Host "Starting strategy_lab on :5053 ..." -ForegroundColor Cyan
Stop-Port 5053
$slDir = Join-Path $Root "strategy"
$logSL = Join-Path $LogDir "strategy_lab.log"
$slArgs = @(
    "-NoProfile","-ExecutionPolicy","Bypass","-Command",
    "Set-Location '$slDir'; & '$Python' -m streamlit run strategy_core\dashboard\app.py --server.port 5053 --server.address 127.0.0.1 --server.headless true --browser.gatherUsageStats false *>> '$logSL'"
)
$slProc = Start-Process -FilePath "powershell.exe" -ArgumentList $slArgs -WindowStyle Hidden -PassThru
Write-Host "  PID $($slProc.Id), log: $logSL" -ForegroundColor Gray

# options_bot is also Streamlit; same inline pattern as strategy_lab.
Write-Host "Starting options_bot on :5054 ..." -ForegroundColor Cyan
Stop-Port 5054
$obDir = Join-Path $Root "options_bot"
$logOB = Join-Path $LogDir "options_bot.log"
$obArgs = @(
    "-NoProfile","-ExecutionPolicy","Bypass","-Command",
    "Set-Location '$obDir'; & '$Python' -m streamlit run dashboard\app.py --server.port 5054 --server.address 127.0.0.1 --server.headless true --browser.gatherUsageStats false *>> '$logOB'"
)
$obProc = Start-Process -FilePath "powershell.exe" -ArgumentList $obArgs -WindowStyle Hidden -PassThru
Write-Host "  PID $($obProc.Id), log: $logOB" -ForegroundColor Gray

Start-Service- -name "shell" -workDir $Root -module "shell" -port 5050 `
    -extraEnv @{
        AI_TRADE_BOT_URL    = "http://127.0.0.1:5051"
        MARKET_AGENTS_URL   = "http://127.0.0.1:5052"
        STRATEGY_LAB_URL    = "http://127.0.0.1:5053"
        OPTIONS_BOT_URL     = "http://127.0.0.1:5054"
        # Master monitor → Telegram (same paper-trading bot the other projects use).
        # Leave unset to disable Telegram; manager events still log to the page.
        TELEGRAM_BOT_TOKEN  = "8704847662:AAGpCgLCgJsX8QWAK_qJ3xHxH1yz8EL-mxc"
        TELEGRAM_CHAT_ID    = "8366280660"
    }

Write-Host ""
Write-Host "TradeHub services starting. Give them ~10s (Streamlit boots slowly), then open:" -ForegroundColor Green
Write-Host "  http://127.0.0.1:5050   (shell - start here)" -ForegroundColor White
Write-Host "  http://127.0.0.1:5051   (AI Trade Bot)" -ForegroundColor Gray
Write-Host "  http://127.0.0.1:5052   (Market Agents)" -ForegroundColor Gray
Write-Host "  http://127.0.0.1:5053   (Strategy Lab)" -ForegroundColor Gray
Write-Host "  http://127.0.0.1:5054   (Options Bot)" -ForegroundColor Gray
Write-Host ""
Write-Host "Logs: $LogDir" -ForegroundColor Gray
