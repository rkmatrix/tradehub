@echo off
REM ============================================================================
REM Opening Range Scalping Bot -- Elite 7-Layer Intelligence
REM ============================================================================
REM
REM This script launches the Opening Range Bot with proper error handling
REM and environment setup.
REM
REM Usage:
REM   - Double-click to start the bot
REM   - Press Ctrl+C to stop the bot gracefully
REM
REM Requirements:
REM   - Python 3.8+ installed
REM   - .env file configured with Alpaca API keys + Telegram credentials
REM   - MODE variable set to PAPER in .env (for safe paper trading)
REM ============================================================================

title Opening Range Scalping Bot - Elite 7-Layer Intelligence

REM Change to script directory (project root)
cd /d "%~dp0"

echo ============================================================================
echo   OPENING RANGE SCALPING BOT
echo   7-Layer Intelligence Architecture
echo ============================================================================
echo.
echo   Current Directory: %CD%
echo   Timestamp: %DATE% %TIME%
echo.
echo ============================================================================
echo.

REM Check if Python is available
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH
    echo.
    echo Please install Python 3.8 or higher from https://www.python.org/
    echo.
    pause
    exit /b 1
)

REM Check if .env file exists
if not exist ".env" (
    echo [ERROR] .env file not found
    echo.
    echo Please create a .env file with your configuration.
    echo Copy .env.example to .env and fill in your API keys.
    echo Required: APCA_API_KEY_ID, APCA_API_SECRET_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
    echo.
    pause
    exit /b 1
)

REM Check if config file exists
if not exist "configs\opening_range.yaml" (
    echo [ERROR] Configuration file not found: configs\opening_range.yaml
    echo.
    echo Please ensure the opening range configuration file exists.
    echo.
    pause
    exit /b 1
)

REM Create required data directories
if not exist "data\meta" mkdir "data\meta"
if not exist "data\logs" mkdir "data\logs"

echo [INFO] Starting Opening Range Bot...
echo [INFO] Mode: PAPER (check .env to verify)
echo [INFO] Log file: data\logs\opening_range_bot.log
echo [INFO] Press Ctrl+C to stop the bot gracefully
echo.
echo ============================================================================
echo.

REM Run the opening range bot
python runner\opening_range_runner.py

REM Check exit code
if errorlevel 1 (
    echo.
    echo ============================================================================
    echo [ERROR] Bot exited with an error!
    echo ============================================================================
    echo.
    echo Check the log file for details: data\logs\opening_range_bot.log
    echo.
    echo Common issues:
    echo   - API keys not configured in .env
    echo   - Network connection issues
    echo   - Invalid configuration in opening_range.yaml
    echo   - Market is closed (bot will idle until next open)
    echo.
    pause
    exit /b 1
) else (
    echo.
    echo ============================================================================
    echo [INFO] Bot stopped normally
    echo ============================================================================
    echo.
    echo Check the log file for session details: data\logs\opening_range_bot.log
    echo.
    pause
)
