# One scan tick + one manage tick against Alpaca paper, then exit.
# Use this to verify end-to-end wiring without committing to a full session.

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if (-not (Test-Path ".env")) {
    Write-Host "ERROR: .env not found. Run .\scripts\check_setup.ps1 first." -ForegroundColor Red
    exit 1
}

Write-Host "Running one scan + one manage tick against Alpaca paper..." -ForegroundColor Cyan
python simulate.py --once
