# Start the trading bot. Runs continuously; Ctrl-C to stop.
# Use .\scripts\run_dashboard.ps1 in a second terminal to watch what it's doing.

$ErrorActionPreference = "Stop"

# Resolve project root from this script's location
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if (-not (Test-Path ".env")) {
    Write-Host "ERROR: .env not found." -ForegroundColor Red
    Write-Host "Run .\scripts\check_setup.ps1 first to set up the environment." -ForegroundColor Yellow
    exit 1
}

Write-Host "Starting Options Bot (paper trading)..." -ForegroundColor Cyan
Write-Host "Project root: $projectRoot"
Write-Host "Press Ctrl-C to stop. The dashboard reads from the same SQLite DB and will keep working."
Write-Host ""

python -m options_bot.main
