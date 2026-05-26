"""End-of-day paper trading entry point. Run at ~3:55pm ET (or anytime — agents handle off-hours).

Each agent computes its signal from today's data. If market is open, orders are placed.
If closed, signals are logged but no orders are submitted (dry_run mode).
"""
from __future__ import annotations

from live.agents import AgentConfig, OvernightGapAgent, RSI2Agent, WheelAgent
from live.broker import get_trading_client, is_market_open
from live.journal import tail_signals, tail_fills


# Per-agent capital allocation (in paper-account dollars).
# Conservative: $5k each so a misfire never crosses 5% of the $117k paper account.
AGENTS = [
    OvernightGapAgent(AgentConfig(name="OvernightGap", symbol="QQQ",  allocated_capital=5_000)),
    RSI2Agent       (AgentConfig(name="RSI2",         symbol="IWM",  allocated_capital=5_000)),
    # Wheel on AAPL: ~$305/share -> ~$30.5k collateral per contract. $32k allocation gives headroom.
    # Moved off SPY to avoid CC accidentally calling away user's existing SPY shares.
    WheelAgent      (AgentConfig(name="Wheel",        symbol="AAPL", allocated_capital=32_000)),
]


def main():
    client = get_trading_client()
    clock = client.get_clock()
    print(f"Market open={clock.is_open} | timestamp={clock.timestamp} | next_close={clock.next_close}")
    for agent in AGENTS:
        print(f"\n--- {agent.cfg.name} on {agent.cfg.symbol} ---")
        agent.run_close()

    print("\nRecent signals:")
    for ts, ag, sym, action, qty, reason in tail_signals(15):
        print(f"  {ts}  {ag:14s}  {sym:5s}  {action:18s}  qty={qty:.4f}  {reason}")

    print("\nRecent fills:")
    fills = tail_fills(10)
    if not fills:
        print("  (none yet)")
    for ts, ag, sym, side, qty, price, status in fills:
        print(f"  {ts}  {ag:14s}  {sym:5s}  {side:25s}  filled={qty} @ {price}  {status}")


if __name__ == "__main__":
    main()
