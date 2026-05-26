"""Print a status report: account, per-agent positions (from journal), recent activity."""
from __future__ import annotations

from live.broker import get_trading_client
from live.journal import get_agent_position, tail_fills, tail_signals


AGENTS = [
    ("OvernightGap", "QQQ"),
    ("RSI2",         "IWM"),
    ("Wheel",        "AAPL"),
]


def main():
    client = get_trading_client()
    acct = client.get_account()
    clock = client.get_clock()
    print("=" * 70)
    print(f"Alpaca Paper Account")
    print("=" * 70)
    print(f"  Status:        {acct.status}")
    print(f"  Equity:        ${float(acct.equity):,.2f}")
    print(f"  Cash:          ${float(acct.cash):,.2f}")
    print(f"  Buying power:  ${float(acct.buying_power):,.2f}")
    print(f"  Market open:   {clock.is_open}  (next open {clock.next_open})")
    print()

    print("Per-agent positions (from journal):")
    for agent, symbol in AGENTS:
        pos = get_agent_position(agent, symbol)
        print(f"  {agent:14s}  {symbol:5s}  qty={pos:.4f}")
    print()

    print("Full Alpaca positions (your account; agents do NOT manage these unless symbol matches above):")
    for p in client.get_all_positions():
        print(f"  {p.symbol:6s}  qty={float(p.qty):.4f}  mkt_value=${float(p.market_value):,.2f}  "
              f"unrealized_pl=${float(p.unrealized_pl):,.2f}")
    print()

    print("Last 10 signals:")
    sigs = tail_signals(10)
    if not sigs:
        print("  (none)")
    for ts, ag, sym, action, qty, reason in sigs:
        print(f"  {ts}  {ag:14s}  {sym:5s}  {action:20s}  qty={qty:.4f}  {reason}")
    print()

    print("Last 10 fills:")
    fills = tail_fills(10)
    if not fills:
        print("  (none)")
    for ts, ag, sym, side, qty, price, status in fills:
        print(f"  {ts}  {ag:14s}  {sym:5s}  {side:25s}  filled={qty} @ {price}  {status}")


if __name__ == "__main__":
    main()
