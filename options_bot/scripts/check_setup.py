"""Pre-flight check: verify everything the bot needs before you start trading.

Runs five checks and prints a clear green/yellow/red report:
1. .env exists and TRADING_MODE=paper
2. Alpaca paper API keys work (calls /v2/account)
3. Alpaca options chain endpoint returns data for SPY
4. Finnhub key works (optional — bot still runs without it; long-straddle won't fire)
5. SQLite DB can be initialized

Run with:
    python scripts/check_setup.py
or:
    .\\scripts\\check_setup.ps1
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
RESET = "\033[0m"
BOLD = "\033[1m"


def ok(msg: str) -> None:
    print(f"  {GREEN}✓{RESET} {msg}")


def warn(msg: str) -> None:
    print(f"  {YELLOW}!{RESET} {msg}")


def fail(msg: str) -> None:
    print(f"  {RED}✗{RESET} {msg}")


def header(msg: str) -> None:
    print(f"\n{BOLD}{msg}{RESET}")


def main() -> int:
    print(f"{BOLD}Options Bot — Setup Check{RESET}")
    print("=" * 60)

    # Check 1: .env file
    header("1. Environment file (.env)")
    env_path = Path(".env")
    if not env_path.exists():
        fail(".env not found. Copy from .env.example and fill in your keys.")
        print("\n     cp .env.example .env")
        print("     # then edit .env to add your Alpaca paper keys")
        return 1
    ok(f"Found {env_path.resolve()}")

    # Check 2: settings + paper-only guard
    header("2. Settings + paper-only guard")
    try:
        from options_bot.settings import get_settings
        settings = get_settings()
    except Exception as e:
        fail(f"Settings failed to load: {e}")
        return 1
    if settings.trading_mode != "paper":
        fail(f"TRADING_MODE='{settings.trading_mode}' — this project only allows 'paper'.")
        return 1
    ok("TRADING_MODE=paper (live trading is structurally blocked)")
    if not settings.alpaca_api_key or not settings.alpaca_api_secret:
        fail("ALPACA_API_KEY / ALPACA_API_SECRET not set in .env")
        print("\n     Get free paper-trading keys at:")
        print("     https://app.alpaca.markets/paper/dashboard/overview")
        return 1
    ok("Alpaca API key/secret are set")

    # Check 3: Alpaca paper API works
    header("3. Alpaca paper API connectivity")
    try:
        resp = httpx.get(
            f"{settings.alpaca_paper_base_url}/v2/account",
            headers={
                "APCA-API-KEY-ID": settings.alpaca_api_key,
                "APCA-API-SECRET-KEY": settings.alpaca_api_secret,
            },
            timeout=10.0,
        )
        if resp.status_code != 200:
            fail(f"Alpaca /v2/account returned HTTP {resp.status_code}: {resp.text[:200]}")
            return 1
        acct = resp.json()
        equity = float(acct.get("equity", 0))
        ok(f"Connected to Alpaca paper. Account equity: ${equity:,.2f}")
        is_paper = acct.get("status") == "ACTIVE" and "paper" in settings.alpaca_paper_base_url
        if not is_paper:
            warn("Account exists but doesn't look like a paper account — double-check your keys.")
    except Exception as e:
        fail(f"Alpaca connectivity check failed: {e}")
        return 1

    # Check 4: Alpaca options chain returns data
    header("4. Alpaca options data")
    try:
        today = datetime.now(UTC).date()
        end_date = today + timedelta(days=60)
        resp = httpx.get(
            f"{settings.alpaca_data_base_url}/v1beta1/options/snapshots/SPY",
            headers={
                "APCA-API-KEY-ID": settings.alpaca_api_key,
                "APCA-API-SECRET-KEY": settings.alpaca_api_secret,
            },
            params={
                "feed": "indicative",
                "limit": 10,
                "expiration_date_gte": today.isoformat(),
                "expiration_date_lte": end_date.isoformat(),
            },
            timeout=15.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            snaps = data.get("snapshots", {})
            if snaps:
                ok(f"Options data live — retrieved {len(snaps)} SPY contract snapshots")
            else:
                warn("Options endpoint responded but returned no snapshots. "
                     "This is normal outside market hours; should populate during RTH.")
        elif resp.status_code == 403:
            fail("Alpaca options API returned 403. Your account may not have options data enabled yet — "
                 "enable options trading in your Alpaca paper dashboard.")
        else:
            warn(f"Options endpoint returned HTTP {resp.status_code}. May still work via the SDK; "
                 "we'll know on the first scan.")
    except Exception as e:
        warn(f"Options data check inconclusive: {e}")

    # Check 5: Finnhub (optional)
    header("5. Finnhub earnings calendar (optional)")
    if not settings.finnhub_api_key:
        warn("No FINNHUB_API_KEY set. The bot will run, but the long-straddle (earnings) strategy "
             "will never fire because it can't see earnings dates.")
        print("\n     Free key at: https://finnhub.io/register")
    else:
        try:
            resp = httpx.get(
                "https://finnhub.io/api/v1/calendar/earnings",
                params={
                    "from": datetime.now(UTC).date().isoformat(),
                    "to": (datetime.now(UTC).date() + timedelta(days=14)).isoformat(),
                    "symbol": "AAPL",
                    "token": settings.finnhub_api_key,
                },
                timeout=10.0,
            )
            if resp.status_code == 200:
                ok("Finnhub key works")
            elif resp.status_code == 401:
                fail("Finnhub returned 401 — key is invalid")
            else:
                warn(f"Finnhub returned HTTP {resp.status_code}")
        except Exception as e:
            warn(f"Finnhub check failed: {e}")

    # Check 6: DB init
    header("6. SQLite trade log")
    try:
        from options_bot.persistence.db import init_db
        init_db(settings.db_path)
        ok(f"DB initialized at {Path(settings.db_path).resolve()}")
    except Exception as e:
        fail(f"DB init failed: {e}")
        return 1

    # Summary
    print("\n" + "=" * 60)
    print(f"{GREEN}{BOLD}Setup looks good.{RESET} Next steps:")
    print()
    print(f"  1. Start the bot:           {BOLD}.\\scripts\\run_bot.ps1{RESET}")
    print(f"  2. Open the dashboard:      {BOLD}.\\scripts\\run_dashboard.ps1{RESET}")
    print("     (or in a 2nd terminal:   streamlit run dashboard/app.py)")
    print()
    print("  During US market hours (09:30-16:00 ET / 13:30-20:00 UTC) the bot will")
    print("  scan every 5 minutes and manage open positions every minute.")
    print()
    print("  Outside market hours: the bot still scans but option quotes may be stale")
    print("  and most decisions will be 'skip' with a clear reason. That's expected.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
