"""Market-open paper trading entry point. Run at ~9:35am ET.

Currently used only by Overnight Gap (which exits at the open).
"""
from __future__ import annotations

from live.agents import AgentConfig, OvernightGapAgent
from live.broker import get_trading_client
from live.journal import tail_fills, tail_signals


AGENTS = [
    OvernightGapAgent(AgentConfig(name="OvernightGap", symbol="QQQ", allocated_capital=5_000)),
]


def main():
    client = get_trading_client()
    clock = client.get_clock()
    print(f"Market open={clock.is_open} | timestamp={clock.timestamp}")
    for agent in AGENTS:
        print(f"\n--- {agent.cfg.name} on {agent.cfg.symbol}: run_open ---")
        agent.run_open()

    print("\nRecent signals:")
    for ts, ag, sym, action, qty, reason in tail_signals(10):
        print(f"  {ts}  {ag:14s}  {sym:5s}  {action:18s}  qty={qty:.4f}  {reason}")


if __name__ == "__main__":
    main()
