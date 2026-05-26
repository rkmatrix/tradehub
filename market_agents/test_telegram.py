"""Quick test — sends one Telegram message to verify setup. Run: python test_telegram.py"""
from live.notify import send, _telegram_configured

if not _telegram_configured():
    print("Telegram not configured. Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env first.")
    print("See .env for instructions on getting these.")
else:
    ok = send("Trading-agents Telegram test OK. You'll see fills/halts here.")
    print("Sent OK" if ok else "Failed — check token + chat ID")
