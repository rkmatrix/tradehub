"""In-memory broker adapter for integration tests.

Implements BrokerAdapter so the same engine code runs against it as against Alpaca.
Synthesizes chains using BS pricing at a configurable IV per symbol. Tracks positions
across calls so multi-tick lifecycle tests work (open → manage → close).

This is *only* a test fixture. It's not in the main package because nothing in
production should ever import it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from options_bot.brokers.base import (
    AccountSnapshot,
    BrokerAdapter,
    EquityBar,
    OptionChainSnapshot,
    OptionContract,
    OptionQuote,
    OptionRight,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    Position,
)
from options_bot.brokers.occ_symbol import encode_occ
from options_bot.data.greeks import bs_greeks


@dataclass
class SymbolState:
    """Synthetic per-symbol market state. Mutate between ticks to simulate price moves."""
    spot: float
    iv: float                      # ATM IV used to price the synthetic chain
    bar_trend_pct: float = 0.0     # daily drift to bake into the synthetic equity bars
    bar_volatility: float = 0.01   # daily noise stdev
    strike_spacing: float = 5.0
    chain_strike_each_side: int = 16


@dataclass
class MockBrokerState:
    equity: float = 100_000.0
    buying_power: float = 100_000.0
    cash: float = 100_000.0
    positions: dict[str, Position] = field(default_factory=dict)  # keyed by OCC symbol
    orders: list[OrderResult] = field(default_factory=list)
    symbol_state: dict[str, SymbolState] = field(default_factory=dict)
    next_order_id: int = 1
    today: date = field(default_factory=lambda: datetime.now(UTC).date())


class MockBroker(BrokerAdapter):
    """Deterministic synthetic broker for integration tests."""

    name = "mock-paper"

    def __init__(self, state: MockBrokerState | None = None) -> None:
        self.state = state or MockBrokerState()

    # ---- helpers test code uses to script scenarios ----

    def set_symbol(self, symbol: str, *, spot: float, iv: float,
                   bar_trend_pct: float = 0.0, bar_volatility: float = 0.01,
                   strike_spacing: float = 5.0) -> None:
        self.state.symbol_state[symbol] = SymbolState(
            spot=spot, iv=iv, bar_trend_pct=bar_trend_pct,
            bar_volatility=bar_volatility, strike_spacing=strike_spacing,
        )

    def move_spot(self, symbol: str, new_spot: float) -> None:
        """Simulate a price move between ticks."""
        if symbol in self.state.symbol_state:
            self.state.symbol_state[symbol].spot = new_spot

    def set_iv(self, symbol: str, new_iv: float) -> None:
        if symbol in self.state.symbol_state:
            self.state.symbol_state[symbol].iv = new_iv

    # ---- BrokerAdapter contract ----

    async def get_account(self) -> AccountSnapshot:
        return AccountSnapshot(
            equity=self.state.equity,
            buying_power=self.state.buying_power,
            cash=self.state.cash,
            snapshot_ts=datetime.now(UTC),
        )

    async def get_positions(self) -> list[Position]:
        return list(self.state.positions.values())

    async def get_equity_bars(self, symbol: str, lookback_days: int) -> list[EquityBar]:
        """Generate deterministic bars with clean ADX/EMA characteristics.

        Trending: bar_trend_pct != 0 produces a clear directional drift → high ADX, EMA slope.
        Ranging: bar_trend_pct == 0 produces mean-zero sinusoidal oscillation → low ADX, flat EMA.

        The sinusoidal noise (rather than Box-Muller) keeps tests reproducible AND prevents
        accidental persistent drift that would make ranging scenarios test as trending.
        """
        import math
        sym = self.state.symbol_state.get(symbol)
        if sym is None:
            return []
        out: list[EquityBar] = []
        today = self.state.today
        days = min(lookback_days, 300)
        # End price = current spot; walk backwards to derive start price.
        end_price = sym.spot
        # Trending case: compounded drift over 'days'. Ranging case (trend=0): start ≈ end.
        compound_drift = (1 + sym.bar_trend_pct) ** days if sym.bar_trend_pct != 0 else 1.0
        start_price = end_price / max(compound_drift, 1e-9)
        price = start_price
        for i in range(days):
            # Sinusoidal noise — mean-zero, no random walk drift. Two frequencies for non-periodic look.
            n = math.sin(i * 0.9) + 0.4 * math.sin(i * 0.31)
            ret = sym.bar_trend_pct + sym.bar_volatility * n
            price = price * (1 + ret)
            d = today - timedelta(days=days - i - 1)
            intra = sym.bar_volatility * 1.5
            h = price * (1 + intra)
            low = price * (1 - intra)
            o = price * (1 - sym.bar_volatility * 0.3)
            out.append(EquityBar(
                symbol=symbol, date=d,
                open=o, high=h, low=low, close=price, volume=1_000_000,
            ))
        return out

    async def get_chain(self, symbol: str, expiry_min: date, expiry_max: date) -> OptionChainSnapshot:
        sym = self.state.symbol_state.get(symbol)
        ts = datetime.now(UTC)
        if sym is None:
            return OptionChainSnapshot(underlying=symbol, snapshot_ts=ts, spot=0.0, quotes=[])
        # Pick a Friday-ish expiry within window. We synthesize three expiries to give
        # the strategy DTE windows a real choice.
        expiries: list[date] = []
        for dte in (10, 35, 60):
            exp = self.state.today + timedelta(days=dte)
            if expiry_min <= exp <= expiry_max:
                expiries.append(exp)
        if not expiries:
            return OptionChainSnapshot(underlying=symbol, snapshot_ts=ts, spot=sym.spot, quotes=[])
        quotes: list[OptionQuote] = self._build_quotes(symbol, sym, expiries, ts)
        return OptionChainSnapshot(underlying=symbol, snapshot_ts=ts, spot=sym.spot, quotes=quotes)

    async def get_quotes(self, contracts: Sequence[OptionContract]) -> list[OptionQuote]:
        """Re-price each contract using the symbol's current spot/IV (lets management
        ticks see the position move as we mutate symbol state between calls)."""
        ts = datetime.now(UTC)
        out: list[OptionQuote] = []
        for c in contracts:
            sym = self.state.symbol_state.get(c.underlying)
            if sym is None:
                continue
            T = max((c.expiry - self.state.today).days, 0) / 365.0
            if T <= 0:
                continue
            g = bs_greeks(S=sym.spot, K=c.strike, T=T, r=0.045, q=0.0,
                          sigma=sym.iv, is_call=(c.right is OptionRight.CALL))
            mid = max(0.05, g.price)
            half = max(0.02, mid * 0.01)
            out.append(OptionQuote(
                contract=c, bid=mid - half, ask=mid + half, last=mid,
                bid_size=20, ask_size=20, volume=500, open_interest=2000,
                iv=sym.iv, snapshot_ts=ts,
            ))
        return out

    async def place_order(self, request: OrderRequest) -> OrderResult:
        """Simulate immediate full fill at the requested limit price."""
        oid = f"mock-{self.state.next_order_id:06d}"
        self.state.next_order_id += 1
        # Translate legs into Position rows. spread_qty * ratio_qty contracts per leg.
        for leg in request.legs:
            qty_signed = leg.ratio_qty * request.spread_qty
            if leg.side is OrderSide.SELL:
                qty_signed = -qty_signed
            occ = leg.contract.occ_symbol
            existing = self.state.positions.get(occ)
            sym = self.state.symbol_state.get(leg.contract.underlying)
            spot = sym.spot if sym else 0.0
            iv = sym.iv if sym else 0.30
            T = max((leg.contract.expiry - self.state.today).days, 0) / 365.0
            mark = (
                bs_greeks(S=spot, K=leg.contract.strike, T=T or 0.01, r=0.045, q=0.0,
                          sigma=iv, is_call=(leg.contract.right is OptionRight.CALL)).price
                if spot > 0 else 1.0
            )
            if existing is None or existing.qty + qty_signed == 0:
                if existing is not None and existing.qty + qty_signed == 0:
                    del self.state.positions[occ]
                else:
                    self.state.positions[occ] = Position(
                        contract=leg.contract,
                        qty=qty_signed,
                        avg_entry_price=mark,
                        current_mark=mark,
                        unrealized_pnl=0.0,
                    )
            else:
                new_qty = existing.qty + qty_signed
                self.state.positions[occ] = Position(
                    contract=existing.contract,
                    qty=new_qty,
                    avg_entry_price=existing.avg_entry_price,
                    current_mark=mark,
                    unrealized_pnl=0.0,
                )
        result = OrderResult(
            broker_order_id=oid,
            status=OrderStatus.FILLED,
            submitted_at=datetime.now(UTC),
            filled_price=request.limit_price,
            filled_qty=request.spread_qty,
        )
        self.state.orders.append(result)
        return result

    async def cancel_order(self, broker_order_id: str) -> None:
        return None

    async def get_order(self, broker_order_id: str) -> OrderResult:
        for o in self.state.orders:
            if o.broker_order_id == broker_order_id:
                return o
        raise KeyError(broker_order_id)

    # ---- methods the scheduler reaches for via duck typing ----

    async def _get_spot(self, symbol: str) -> float:
        sym = self.state.symbol_state.get(symbol)
        return sym.spot if sym else 0.0

    # ---- chain synthesis ----

    @staticmethod
    def _build_quotes(symbol: str, sym: SymbolState, expiries: list[date],
                      ts: datetime) -> list[OptionQuote]:
        quotes: list[OptionQuote] = []
        base = round(sym.spot / sym.strike_spacing) * sym.strike_spacing
        for expiry in expiries:
            T = max((expiry - ts.date()).days, 0) / 365.0
            if T <= 0:
                continue
            for i in range(-sym.chain_strike_each_side, sym.chain_strike_each_side + 1):
                K = base + i * sym.strike_spacing
                if K <= 0:
                    continue
                for right in (OptionRight.CALL, OptionRight.PUT):
                    g = bs_greeks(
                        S=sym.spot, K=K, T=T, r=0.045, q=0.0,
                        sigma=sym.iv, is_call=(right is OptionRight.CALL),
                    )
                    mid = max(0.05, g.price)
                    half = max(0.02, mid * 0.01)
                    occ = encode_occ(symbol, expiry, right, K)
                    quotes.append(OptionQuote(
                        contract=OptionContract(
                            occ_symbol=occ, underlying=symbol, expiry=expiry,
                            strike=K, right=right,
                        ),
                        bid=mid - half, ask=mid + half, last=mid,
                        bid_size=20, ask_size=20, volume=500, open_interest=2000,
                        iv=sym.iv, snapshot_ts=ts,
                    ))
        return quotes
