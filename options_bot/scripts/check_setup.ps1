# Verify your environment is configured correctly before running the bot.
# Idempotent — safe to run any time.

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

# Force ANSI color support in PowerShell so the green/yellow/red marks render
$env:PYTHONIOENCODING = "utf-8"
$env:TERM = "xterm-256color"

python scripts/check_setup.py
