# Launch the Streamlit dashboard in your browser.
# Reads from the SQLite trade log — runs whether or not the bot is currently active.

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

# Ensure dashboard deps are installed
$streamlitInstalled = $false
try {
    python -c "import streamlit" 2>$null
    if ($LASTEXITCODE -eq 0) { $streamlitInstalled = $true }
} catch {}

if (-not $streamlitInstalled) {
    Write-Host "Installing dashboard dependencies (streamlit + plotly)..." -ForegroundColor Yellow
    python -m pip install -e ".[dashboard]"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Dashboard dependency install failed." -ForegroundColor Red
        exit 1
    }
}

Write-Host "Launching dashboard at http://localhost:8501 ..." -ForegroundColor Cyan
Write-Host "Press Ctrl-C in this window to stop the dashboard."
Write-Host ""

python -m streamlit run dashboard/app.py --server.headless false --browser.gatherUsageStats false
