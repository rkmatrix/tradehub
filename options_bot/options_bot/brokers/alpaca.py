"""Alpaca paper-trading adapter.

Implements BrokerAdapter against alpaca-py. Hard rules enforced here:
- The adapter refuses to construct against any non-paper endpoint.
- `place_order` re-validates the endpoint immediately before sending the request,
  belt-and-braces against accidental URL mutation at runtime.

Notes on Alpaca options:
- Alpaca paper supports multi-leg option orders (up to 4 legs) via the MLEG order class.
- Chain snapshots come from OptionHistoricalDataClient; quotes for individual contracts
  share the same client.
- OCC symbol format is the canonical contract identifier (see occ_symbol.py).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from options_bot.brokers.base import (
    AccountSnapshot,
    BrokerAdapter,
    EquityBar,
    OptionChainSnapshot,
    OptionContract,
    OptionQuote,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    Position,
    TimeInForce,
)
from options_bot.brokers.occ_symbol import decode_occ
from options_bot.settings import Settings, assert_paper_only

# alpaca-py imports are deferred inside methods so unit tests that don't touch
# the network can import this module without the SDK installed.


class AlpacaBroker(BrokerAdapter):
    """Paper-trading adapter for Alpaca. Live trading is structurally refused."""

    name = "alpaca-paper"

    def __init__(self, settings: Settings) -> None:
        # First line of defense: refuse a non-paper base URL.
        assert_paper_only(settings.alpaca_paper_base_url)
        assert_paper_only(settings.alpaca_data_base_url)
        if not settings.alpaca_api_key or not settings.alpaca_api_secret:
            raise RuntimeError("Alpaca API key/secret missing. Set ALPACA_API_KEY / ALPACA_API_SECRET in .env.")
        self._settings = settings
        self._trading_client = self._build_trading_client()
        self._option_data_client = self._build_option_data_client()
        self._stock_data_client = self._build_stock_data_client()

    # ---- client builders (deferred imports so test imports stay cheap) ----

    def _build_trading_client(self) -> Any:
        from alpaca.trading.client import TradingClient
        return TradingClient(
            api_key=self._settings.alpaca_api_key,
            secret_key=self._settings.alpaca_api_secret,
            paper=True,  # second line of defense
            url_override=self._settings.alpaca_paper_base_url,
        )

    def _build_option_data_client(self) -> Any:
        from alpaca.data.historical.option import OptionHistoricalDataClient
        return OptionHistoricalDataClient(
            api_key=self._settings.alpaca_api_key,
            secret_key=self._settings.alpaca_api_secret,
            url_override=self._settings.alpaca_data_base_url,
        )

    def _build_stock_data_client(self) -> Any:
        from alpaca.data.historical.stock import StockHistoricalDataClient
        return StockHistoricalDataClient(
            api_key=self._settings.alpaca_api_key,
            secret_key=self._settings.alpaca_api_secret,
            url_override=self._settings.alpaca_data_base_url,
        )

    # ---- account / positions ----

    async def get_account(self) -> AccountSnapshot:
        # alpaca-py trading client methods are sync; we run them in a thread.
        import asyncio
        acct = await asyncio.to_thread(self._trading_client.get_account)
        return AccountSnapshot(
            equity=float(acct.equity),
            buying_power=float(acct.buying_power),
            cash=float(acct.cash),
            snapshot_ts=datetime.now(UTC),
        )

    async def get_positions(self) -> list[Position]:
        import asyncio
        raw_positions = await asyncio.to_thread(self._trading_client.get_all_positions)
        out: list[Position] = []
        for p in raw_positions:
            # Alpaca returns positions for all asset classes; filter to options.
            asset_class = str(getattr(p, "asset_class", "")).lower()
            if "option" not in asset_class:
                continue
            try:
                contract = decode_occ(str(p.symbol))
            except ValueError:
                # Unrecognized symbol shape — skip rather than guessing.
                continue
            qty = int(float(p.qty))
            if str(getattr(p, "side", "long")).lower() == "short":
                qty = -abs(qty)
            out.append(
                Position(
                    contract=contract,
                    qty=qty,
                    avg_entry_price=float(p.avg_entry_price),
                    current_mark=float(p.current_price or p.avg_entry_price),
                    unrealized_pnl=float(p.unrealized_pl or 0.0),
                )
            )
        return out

    # ---- market data ----

    async def get_equity_bars(self, symbol: str, lookback_days: int) -> list[EquityBar]:
        import asyncio
        from datetime import timedelta

        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame
        end = datetime.now(UTC)
        start = end - timedelta(days=lookback_days + 5)  # small cushion for non-trading days
        # IEX feed: only one the free paper subscription is licensed for. SIP needs a paid plan.
        req = StockBarsRequest(
            symbol_or_symbols=symbol, timeframe=TimeFrame.Day,
            start=start, end=end, feed=DataFeed.IEX,
        )
        resp = await asyncio.to_thread(self._stock_data_client.get_stock_bars, req)
        bars_raw = resp.data.get(symbol, [])
        out: list[EquityBar] = []
        for b in bars_raw:
            out.append(
                EquityBar(
                    symbol=symbol,
                    date=b.timestamp.date(),
                    open=float(b.open),
                    high=float(b.high),
                    low=float(b.low),
                    close=float(b.close),
                    volume=int(b.volume),
                )
            )
        return out

    async def get_chain(self, symbol: str, expiry_min: date, expiry_max: date) -> OptionChainSnapshot:
        import asyncio

        from alpaca.data.requests import OptionChainRequest
        req = OptionChainRequest(
            underlying_symbol=symbol,
            expiration_date_gte=expiry_min,
            expiration_date_lte=expiry_max,
        )
        # The SDK returns a dict[occ_symbol -> snapshot] for chains.
        chain_raw = await asyncio.to_thread(self._option_data_client.get_option_chain, req)
        spot = await self._get_spot(symbol)
        now = datetime.now(UTC)
        quotes: list[OptionQuote] = []
        for occ, snap in chain_raw.items():
            try:
                contract = decode_occ(occ)
            except ValueError:
                continue
            q = self._snapshot_to_quote(contract, snap, now)
            if q is not None:
                quotes.append(q)
        return OptionChainSnapshot(underlying=symbol, snapshot_ts=now, spot=spot, quotes=quotes)

    async def get_quotes(self, contracts: Sequence[OptionContract]) -> list[OptionQuote]:
        import asyncio

        from alpaca.data.requests import OptionLatestQuoteRequest
        symbols = [c.occ_symbol for c in contracts]
        if not symbols:
            return []
        req = OptionLatestQuoteRequest(symbol_or_symbols=symbols)
        resp = await asyncio.to_thread(self._option_data_client.get_option_latest_quote, req)
        now = datetime.now(UTC)
        out: list[OptionQuote] = []
        by_occ = {c.occ_symbol: c for c in contracts}
        for occ, quote in resp.items():
            contract = by_occ.get(occ)
            if contract is None:
                continue
            out.append(
                OptionQuote(
                    contract=contract,
                    bid=float(quote.bid_price or 0.0),
                    ask=float(quote.ask_price or 0.0),
                    last=None,
                    bid_size=int(quote.bid_size or 0),
                    ask_size=int(quote.ask_size or 0),
                    volume=0,
                    open_interest=0,
                    iv=None,
                    snapshot_ts=now,
                )
            )
        return out

    async def _get_spot(self, symbol: str) -> float:
        import asyncio

        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockLatestTradeRequest
        req = StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX)
        resp = await asyncio.to_thread(self._stock_data_client.get_stock_latest_trade, req)
        trade = resp[symbol]
        return float(trade.price)

    @staticmethod
    def _snapshot_to_quote(contract: OptionContract, snap: Any, ts: datetime) -> OptionQuote | None:
        # Alpaca's snapshot exposes latestQuote, latestTrade, greeks, impliedVolatility, dailyBar.
        # We tolerate missing fields rather than failing — incomplete snapshots are common for
        # illiquid contracts and we'd rather let the liquidity gate reject them downstream.
        q = getattr(snap, "latest_quote", None)
        bid = float(getattr(q, "bid_price", 0.0) or 0.0) if q else 0.0
        ask = float(getattr(q, "ask_price", 0.0) or 0.0) if q else 0.0
        bid_size = int(getattr(q, "bid_size", 0) or 0) if q else 0
        ask_size = int(getattr(q, "ask_size", 0) or 0) if q else 0
        bar = getattr(snap, "daily_bar", None)
        volume = int(getattr(bar, "volume", 0) or 0) if bar else 0
        oi = int(getattr(snap, "open_interest", 0) or 0)
        iv = getattr(snap, "implied_volatility", None)
        iv_val = float(iv) if iv is not None else None
        last_trade = getattr(snap, "latest_trade", None)
        last = float(getattr(last_trade, "price", 0.0)) if last_trade else None
        return OptionQuote(
            contract=contract,
            bid=bid,
            ask=ask,
            last=last,
            bid_size=bid_size,
            ask_size=ask_size,
            volume=volume,
            open_interest=oi,
            iv=iv_val,
            snapshot_ts=ts,
        )

    # ---- order placement ----

    async def place_order(self, request: OrderRequest) -> OrderResult:
        # Third line of defense: re-validate endpoint right before we send.
        assert_paper_only(self._settings.alpaca_paper_base_url)
        if not 1 <= len(request.legs) <= 4:
            raise ValueError(f"Alpaca supports 1-4 legs per options order, got {len(request.legs)}")
        if request.spread_qty <= 0:
            raise ValueError("spread_qty must be positive")

        import asyncio

        from alpaca.trading.enums import OrderClass, OrderType
        from alpaca.trading.enums import OrderSide as AlpacaSide
        from alpaca.trading.enums import TimeInForce as AlpacaTIF
        from alpaca.trading.requests import LimitOrderRequest, OptionLegRequest

        side_map = {OrderSide.BUY: AlpacaSide.BUY, OrderSide.SELL: AlpacaSide.SELL}
        tif_map = {TimeInForce.DAY: AlpacaTIF.DAY, TimeInForce.GTC: AlpacaTIF.GTC}

        if len(request.legs) == 1:
            leg = request.legs[0]
            req = LimitOrderRequest(
                symbol=leg.contract.occ_symbol,
                qty=leg.ratio_qty * request.spread_qty,
                side=side_map[leg.side],
                type=OrderType.LIMIT,
                time_in_force=tif_map[request.time_in_force],
                limit_price=abs(request.limit_price),
                client_order_id=request.client_order_id,
            )
        else:
            legs_payload = [
                OptionLegRequest(
                    symbol=leg.contract.occ_symbol,
                    ratio_qty=leg.ratio_qty,
                    side=side_map[leg.side],
                )
                for leg in request.legs
            ]
            req = LimitOrderRequest(
                qty=request.spread_qty,
                order_class=OrderClass.MLEG,
                type=OrderType.LIMIT,
                time_in_force=tif_map[request.time_in_force],
                limit_price=abs(request.limit_price),
                legs=legs_payload,
                client_order_id=request.client_order_id,
            )

        order = await asyncio.to_thread(self._trading_client.submit_order, req)
        return self._order_to_result(order)

    async def cancel_order(self, broker_order_id: str) -> None:
        import asyncio
        await asyncio.to_thread(self._trading_client.cancel_order_by_id, broker_order_id)

    async def get_order(self, broker_order_id: str) -> OrderResult:
        import asyncio
        order = await asyncio.to_thread(self._trading_client.get_order_by_id, broker_order_id)
        return self._order_to_result(order)

    @staticmethod
    def _order_to_result(order: Any) -> OrderResult:
        status_str = str(getattr(order, "status", "")).lower()
        status = {
            "new": OrderStatus.ACCEPTED,
            "accepted": OrderStatus.ACCEPTED,
            "pending_new": OrderStatus.PENDING,
            "filled": OrderStatus.FILLED,
            "partially_filled": OrderStatus.PARTIALLY_FILLED,
            "canceled": OrderStatus.CANCELED,
            "cancelled": OrderStatus.CANCELED,
            "rejected": OrderStatus.REJECTED,
            "expired": OrderStatus.EXPIRED,
        }.get(status_str, OrderStatus.PENDING)
        filled_price = getattr(order, "filled_avg_price", None)
        filled_qty = int(float(getattr(order, "filled_qty", 0) or 0))
        return OrderResult(
            broker_order_id=str(order.id),
            status=status,
            submitted_at=getattr(order, "submitted_at", None) or datetime.now(UTC),
            filled_price=float(filled_price) if filled_price else None,
            filled_qty=filled_qty,
            raw={},
        )
