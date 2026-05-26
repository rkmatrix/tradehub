# Strategy Explainers

Plain-English walkthroughs of each strategy: what it is, when it works, when it fails, the Greek profile, and a worked example. Intended as a learning doc for someone new to options.

---

## The Greeks in 60 seconds

Before any of this makes sense:

- **Delta (Δ)** — sensitivity to a $1 move in the underlying. A 0.30 delta call gains ~$0.30 (per share, so $30 per contract) when the stock rises $1. Loosely interpretable as "probability the option finishes ITM" — a 0.30 delta call is ~30% likely to expire in-the-money under the model.
- **Gamma (Γ)** — how delta changes as the stock moves. ATM options have the most gamma. Short gamma is what makes selling premium dangerous: as the stock moves against you, the position's delta gets worse faster.
- **Theta (Θ)** — daily decay. Long options have negative theta (you lose money to time every day). Short options have positive theta (you collect it). This is why premium-selling works in steady markets — every day the clock pays you.
- **Vega (𝛎)** — sensitivity to a 1-point change in implied volatility. Long options are positive vega (you benefit when IV rises), short are negative. Big news → IV often spikes → big vega losses for short premium.

---

## 1. Iron Condor (Premium-Selling)

### What it is

You sell an OTM call, buy a further-OTM call, sell an OTM put, buy a further-OTM put — all same expiry. Four legs, defined risk on both sides, you collect a net credit upfront.

```
   Premium collected (max profit)
    ┌──────────────────┐
    │                  │   put long       put short      call short    call long
    │                  │       ▼              ▼              ▼            ▼
────┘                  └────────────────────────────────────────────────────────
                            ↑──── Profit zone (price stays here at expiry) ────↑
   Long put strike     Short put strike         Short call strike    Long call strike
   = max loss left     = breakeven minus        = breakeven plus     = max loss right
                         credit                    credit
```

### When it works

Underlying chops sideways, time passes, IV contracts, options decay. You keep the credit. Best regime: **high IV (rank 70+), low ADX (≤25), no earnings within 14 days**.

### When it fails

A big move in either direction breaches a short strike → loss grows quickly. The 2× stop-loss rule caps this — if losses hit twice the credit received, close immediately.

### Greek profile at entry

- **Delta**: ~0 (deliberately neutral by symmetric strike selection)
- **Theta**: positive (time is on your side)
- **Vega**: negative (a vol expansion hurts you — this is the main risk)
- **Gamma**: negative (the position gets worse as the underlying moves toward a short strike)

### Worked example

SPY at $500, IV Rank 78, ADX 14, no earnings within 14 days.

- 35 DTE
- Short put at $470 (0.20 delta), long put at $465
- Short call at $530 (0.20 delta), long call at $535
- Wing width $5
- Credit: $1.45/share = $145/spread
- Max loss: ($5 − $1.45) × 100 = $355/spread
- Breakevens: $468.55 and $531.45
- Will close at: $0.72 (50% profit) or $2.90 (200% loss) or 21 DTE

If SPY chops between 470 and 530 for 14 days, the spread decays ~50%, the bot closes at $0.72 and books +$73/spread. If SPY tags 470 with a few weeks to go, theta starts losing the race to gamma — the stop-loss closes us out before it gets worse.

---

## 2. Debit Vertical (Directional)

### What it is

You buy an option closer to ATM (delta 0.40–0.50) and sell another further OTM in the same direction. Bull call spread for bullish bias, bear put spread for bearish.

- **Bull call spread**: long ITM-to-ATM call + short OTM call at higher strike. You pay a debit; profits if stock rises.
- **Bear put spread**: long ITM-to-ATM put + short OTM put at lower strike. You pay a debit; profits if stock falls.

```
                                       Max profit (capped by short)
                                     ▲
                                     │ ┌─────────────────────
                                     │ │
                                     │ │
                                     │ │
   ───────────────────────────────────┼─┘
                                     │ Long strike     Short strike
              Max loss (debit paid) ──┘
```

### When it works

The underlying *trends* in the direction you're betting on, *AND* IV is low (so you're not overpaying for the option). Best regime: **low IV (rank ≤30), ADX ≥25 with confirming EMA slope**.

### When it fails

- Underlying moves opposite or chops sideways → option decays, you lose the debit
- IV crashes after you buy → vega-hit even if the underlying eventually moves your way
- You bought right at a turning point → theta works against you while you wait

### Greek profile at entry

- **Delta**: positive (bull call) or negative (bear put) — directional bet
- **Theta**: slightly negative (you're net long, but the short leg pays you back some)
- **Vega**: slightly positive
- **Gamma**: positive but small (the short leg dampens it)

### Worked example

AAPL at $190, IV Rank 22, ADX 32 with EMA sloping up.

- 60 DTE
- Long $190 call (0.50 delta)
- Short $195 call
- Width $5
- Debit: $2.10/share = $210/spread
- Max loss: $210/spread
- Max profit: ($5 − $2.10) × 100 = $290/spread
- Will close at $4.20 (100% gain, 2×) or $1.05 (50% loss) or 21 DTE

If AAPL rallies to $195+ with 30 days to go, the spread is worth ~$5 → ~$4.50 net → bot closes at 2× and books +$240/spread. If AAPL stalls at $190 with three weeks left, time decay erodes the long leg faster than the short → stop-loss saves us before it gets ugly.

---

## 3. Long Straddle (Volatility / Event-Driven)

### What it is

You buy a call AND a put at the same strike (ATM) and same expiry. You pay both premiums. You profit if the underlying moves enough in *either* direction to overcome the combined cost.

```
        ┌── Call value increases here          Put value increases here ──┐
        │                                                                  │
       ╲│╱                                                                 │╲╱
        ╲                                                                  ╱
   ──────╲────────────────────┬─────────┬───────────────────────────────╱──────
                              │         │
                       Lower BE   ATM strike    Upper BE
                       (= K − debit)  (max loss) (= K + debit)
```

### When it works

The underlying makes a **big** move — bigger than the implied move priced into the straddle. Classic use: pre-earnings on a name with a history of post-earnings gaps that exceed the implied move.

### When it fails

- Move is smaller than the implied → both legs lose value → IV crush after the event hammers both → close at a loss
- Underlying barely moves and IV stays elevated → slow theta bleed

### Greek profile at entry

- **Delta**: ~0 (ATM call and ATM put almost cancel)
- **Theta**: very negative (you're long two options worth of time decay)
- **Vega**: very positive (huge vol sensitivity — both legs benefit from IV rises; both crushed by IV declines)
- **Gamma**: high (small moves cause delta to shift quickly — that's the engine of profit)

### Worked example

NVDA at $120, IV Rank 82, earnings in 3 days.

- 10 DTE (covers the earnings event)
- Long $120 call
- Long $120 put
- Debit: $6.00/share total = $600/spread
- Breakevens: $114 and $126
- Will close at $12.00 (100% gain) or $3.00 (50% loss) or morning after earnings

If NVDA gaps to $130 the next morning, the call alone is worth ~$10, the put goes to ~$0.50 → spread worth ~$1050 → bot closes at +$450. If NVDA reports in line and gaps to $122, the call is worth ~$3.50, the put is worth ~$1.50, total $5 → spread worth $500 → ~$100 loss → bot closes at morning-after-earnings (the IV crush would only get worse).

---

## Why the regime detector matters

These strategies don't compete for the same conditions. Selling premium when IV is at the bottom of its range is a terrible idea — you collect peanuts and risk dollars. Buying premium in a quiet, ranging tape is equally bad — you pay theta every day for a move that doesn't come. The regime detector is the gatekeeper that says "now is when this strategy works," and the engine refuses to fire anything else.

## Why these specific exit rules

- **50% profit on credit strategies**: The "last 50%" of a credit spread's profit is the slowest to come and the most exposed to a tail event reversing the trade. Closing early sacrifices some expected value for a *much* better risk-adjusted return.
- **100% gain on debit strategies**: At 2× cost the position has done what it needed to do; holding for more is gambling against the diminishing-returns curve.
- **50% loss stops**: Bigger losses than this are usually the position telling you the thesis was wrong. Re-evaluating beats holding-and-hoping.
- **21 DTE time stop**: In the final three weeks, gamma risk explodes. A position that's been profitable for 4 weeks can give it all back in 4 days. Get out before the slow decay turns into a knife.
- **Morning-after-earnings**: IV crush is fastest right at the open after the event. Holding past it is unrelated to the original thesis (which was about the *event*).

## Where this all comes from

The strategies, DTE windows, delta targets, and exit rules in this bot are drawn from the published literature on options income strategies (notably tastytrade's studies). They are *defaults*. As you collect data — at least 30 closed trades per strategy is the threshold the sizing layer uses — the win-rate prior swaps from these published values to your actual realized stats, and Kelly sizing adapts.
