"""Live paper-trading agents.

Each agent tracks its own position via the journal (not Alpaca account-level positions),
so it never touches the user's pre-existing paper holdings or unrelated symbols.

Schedule:
  - run_close() — 3:55pm ET, decides entry/exit signals on close-of-day data.
  - run_open()  — 9:35am ET, used by overnight strategy to exit positions held overnight.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

from .broker import (
    OrderSide,
    TimeInForce,
    get_account_equity,
    get_trading_client,
    is_market_open,
    submit_market_order,
)
from .journal import (
    get_agent_position,
    log_fill,
    log_signal,
    log_snapshot,
)
from .notify import notify_halt
from .risk import check_halt
from strategies.rsi2_meanrev import rsi

logger = logging.getLogger(__name__)


@dataclass
class AgentConfig:
    name: str
    symbol: str
    allocated_capital: float


def _yf_bars(symbol: str, lookback_days: int = 300) -> pd.DataFrame:
    end = datetime.now()
    start = end - timedelta(days=lookback_days)
    df = yf.download(
        symbol, start=start.strftime("%Y-%m-%d"),
        end=end.strftime("%Y-%m-%d"), auto_adjust=True, progress=False,
    )
    if df.empty:
        return df
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.rename(columns=str.lower)


def _round_qty(dollars: float, price: float) -> float:
    """Fractional share qty, rounded to 4 decimals (Alpaca's max)."""
    if price <= 0:
        return 0.0
    return round(max(dollars / price, 0.0), 4)


class AgentBase:
    def __init__(self, cfg: AgentConfig):
        self.cfg = cfg
        self.client = get_trading_client()

    def _position(self) -> float:
        return get_agent_position(self.cfg.name, self.cfg.symbol)

    def _submit(self, qty: float, side: OrderSide, reason: str, dry_run: bool = False):
        if qty <= 0:
            log_signal(self.cfg.name, self.cfg.symbol, "NOOP", reason=f"qty<=0 ({reason})")
            return None
        log_signal(self.cfg.name, self.cfg.symbol, str(side).split(".")[-1], qty=qty, reason=reason)
        if dry_run:
            return None
        order = submit_market_order(self.client, self.cfg.symbol, qty, side)
        # Wait briefly for fill (market orders fill fast on liquid ETFs)
        for _ in range(8):
            time.sleep(0.5)
            try:
                order = self.client.get_order_by_id(order.id)
                if str(order.status).lower().endswith(("filled", "canceled", "rejected")):
                    break
            except Exception:
                break
        log_fill(self.cfg.name, order)
        return order

    def _snapshot(self):
        try:
            equity = get_account_equity(self.client)
            cash = float(self.client.get_account().cash)
            pos = self._position()
            log_snapshot(self.cfg.name, equity=equity, cash=cash,
                         position_qty=pos, position_symbol=self.cfg.symbol)
        except Exception as e:
            logger.warning("snapshot failed: %s", e)

    def run_close(self):
        """Template method: halt check, then call _do_close()."""
        halted, reason = check_halt(self.cfg.name, self.cfg.allocated_capital)
        if halted:
            log_signal(self.cfg.name, self.cfg.symbol, "HALTED", reason=reason)
            notify_halt(self.cfg.name, reason)
            self._snapshot()
            return
        self._do_close()

    def run_open(self):
        """Exits always allowed even when halted — never trap a position."""
        self._do_open()

    def _do_close(self):
        raise NotImplementedError

    def _do_open(self):
        raise NotImplementedError


# ---------- Agent 3: Overnight Gap ----------

class OvernightGapAgent(AgentBase):
    """Buy at close, sell next open. Skip if VIX>30 or today close-to-close <-2%."""

    VIX_MAX = 30.0
    BIG_DOWN_SKIP = -0.02

    def _do_close(self):
        bars = _yf_bars(self.cfg.symbol, 60)
        if len(bars) < 5:
            log_signal(self.cfg.name, self.cfg.symbol, "ABORT", reason="no_data")
            return
        last_close = float(bars["close"].iloc[-1])
        prev_close = float(bars["close"].iloc[-2])
        today_ret = last_close / prev_close - 1.0

        vix_df = _yf_bars("^VIX", 15)
        vix_last = float(vix_df["close"].iloc[-1]) if not vix_df.empty else float("nan")

        market_open = is_market_open(self.client)
        if vix_last > self.VIX_MAX or today_ret < self.BIG_DOWN_SKIP:
            log_signal(self.cfg.name, self.cfg.symbol, "SKIP",
                       reason=f"VIX={vix_last:.1f} today_ret={today_ret:.2%}")
            self._snapshot()
            return

        if self._position() > 0:
            log_signal(self.cfg.name, self.cfg.symbol, "ALREADY_LONG",
                       reason="overnight position still open; skipping new entry")
            self._snapshot()
            return

        qty = _round_qty(self.cfg.allocated_capital, last_close)
        reason = f"overnight_entry VIX={vix_last:.1f} today_ret={today_ret:.2%}"
        self._submit(qty, OrderSide.BUY, reason=reason, dry_run=not market_open)
        self._snapshot()

    def _do_open(self):
        pos = self._position()
        market_open = is_market_open(self.client)
        if pos > 0:
            self._submit(pos, OrderSide.SELL, reason="overnight_exit", dry_run=not market_open)
        else:
            log_signal(self.cfg.name, self.cfg.symbol, "NO_POSITION", reason="overnight_exit: nothing to sell")
        self._snapshot()


# ---------- Agent 2: RSI-2 Mean Reversion ----------

class RSI2Agent(AgentBase):
    """Connors RSI-2 on close > MA(200). Exit close>MA(5) or RSI(2)>70 or N-day timeout."""

    RSI_ENTRY = 10.0
    RSI_EXIT = 70.0
    MA_TREND = 200
    MA_EXIT = 5
    TIMEOUT_DAYS = 10

    def _do_close(self):
        bars = _yf_bars(self.cfg.symbol, 400)
        if len(bars) < self.MA_TREND + 5:
            log_signal(self.cfg.name, self.cfg.symbol, "ABORT", reason="not_enough_history")
            return
        close = bars["close"]
        rsi2 = rsi(close, 2)
        ma200 = close.rolling(self.MA_TREND).mean()
        ma5 = close.rolling(self.MA_EXIT).mean()
        cur = float(close.iloc[-1])
        cur_rsi = float(rsi2.iloc[-1])
        above_trend = cur > float(ma200.iloc[-1])
        above_ma5 = cur > float(ma5.iloc[-1])

        market_open = is_market_open(self.client)
        pos = self._position()

        if pos == 0:
            if cur_rsi < self.RSI_ENTRY and above_trend:
                qty = _round_qty(self.cfg.allocated_capital, cur)
                self._submit(qty, OrderSide.BUY,
                             reason=f"RSI2_entry RSI={cur_rsi:.1f} above_MA200={above_trend}",
                             dry_run=not market_open)
            else:
                log_signal(self.cfg.name, self.cfg.symbol, "WAIT",
                           reason=f"RSI={cur_rsi:.1f} above_MA200={above_trend}")
        else:
            if above_ma5 or cur_rsi > self.RSI_EXIT:
                self._submit(pos, OrderSide.SELL,
                             reason=f"RSI2_exit RSI={cur_rsi:.1f} close>MA5={above_ma5}",
                             dry_run=not market_open)
            else:
                log_signal(self.cfg.name, self.cfg.symbol, "HOLD",
                           reason=f"RSI={cur_rsi:.1f} close>MA5={above_ma5}")
        self._snapshot()

    def _do_open(self):
        # RSI-2 only acts on close
        return


# ---------- Agent 1: Wheel ----------

class WheelAgent(AgentBase):
    """Real wheel: each Monday 3:55pm, sell weekly option expiring this Friday.

    State machine:
      - If we have no underlying stock from this agent -> sell-to-open a 30-delta cash-secured PUT.
      - If we DO have underlying stock (got assigned last Friday) -> sell-to-open a 30-delta covered CALL.

    Options orders use Alpaca's options API. Requires options trading enabled on the paper account
    (level 2+ for CSP/CC). If chain fetch or order is rejected, logs cleanly and skips.
    """

    IV_PREMIUM = 1.10
    TARGET_DELTA = 0.30
    CONTRACTS = 1  # one weekly contract per cycle

    def _rv30(self, close: pd.Series) -> float:
        import math
        log_ret = (close / close.shift(1)).apply(
            lambda x: 0 if (x is None or x <= 0 or pd.isna(x)) else math.log(x)
        )
        return float(log_ret.rolling(30).std().iloc[-1] * (252 ** 0.5))

    def _has_stock(self) -> float:
        """Underlying stock quantity attributable to this agent (journal-tracked)."""
        return self._position()

    def _do_close(self):
        # Monday only (weekday 0)
        wd = datetime.now().weekday()
        if wd != 0:
            log_signal(self.cfg.name, self.cfg.symbol, "WAIT",
                       reason=f"weekday={wd}; Wheel acts on Mondays")
            self._snapshot()
            return

        from .options import (
            fetch_chain, pick_target_delta_strike, submit_option_limit_order, upcoming_friday,
        )

        bars = _yf_bars(self.cfg.symbol, 90)
        if len(bars) < 35:
            log_signal(self.cfg.name, self.cfg.symbol, "ABORT", reason="not_enough_history")
            return
        S = float(bars["close"].iloc[-1])
        sigma_rv = self._rv30(bars["close"])
        sigma = max(sigma_rv * self.IV_PREMIUM, 0.05)
        expiry = upcoming_friday()
        market_open = is_market_open(self.client)

        try:
            chain = fetch_chain(self.cfg.symbol, expiry)
        except Exception as e:
            log_signal(self.cfg.name, self.cfg.symbol, "OPTIONS_API_ERROR",
                       reason=f"chain fetch failed: {e!r}. "
                              f"Likely need to enable options trading in Alpaca paper UI.")
            self._snapshot()
            return

        if not chain:
            log_signal(self.cfg.name, self.cfg.symbol, "EMPTY_CHAIN",
                       reason=f"No chain for expiry {expiry.date()}")
            self._snapshot()
            return

        stock_qty = self._has_stock()
        opt_type = "C" if stock_qty >= 100 else "P"
        leg = "covered_call" if opt_type == "C" else "cash_secured_put"

        sym, info = pick_target_delta_strike(
            chain, opt_type, S, self.TARGET_DELTA, expiry, sigma,
        )
        if not sym:
            log_signal(self.cfg.name, self.cfg.symbol, "NO_STRIKE",
                       reason=f"could not find {opt_type} near {self.TARGET_DELTA} delta in chain ({len(chain)} contracts)")
            self._snapshot()
            return

        # Limit at the bid (we're SELLing; bid is the worst price we'd accept).
        # If quotes are missing, fall back to BS-priced mid.
        limit = info["bid"] if info["bid"] > 0 else (info["mid"] or 0)
        if limit <= 0:
            # BS fallback for limit price
            from config import RISK_FREE_RATE
            from strategies.wheel import bs_put_price, bs_call_price
            T = max((expiry - datetime.now()).total_seconds() / (365 * 86400), 1e-4)
            if opt_type == "P":
                limit = bs_put_price(S, info["strike"], T, sigma, RISK_FREE_RATE)
            else:
                limit = bs_call_price(S, info["strike"], T, sigma, RISK_FREE_RATE)

        reason = (
            f"{leg}: SELL {self.CONTRACTS}x {sym} | strike={info['strike']} delta={info['delta']:.2f} "
            f"limit=${limit:.2f} | spot={S:.2f} | est_premium=${limit*100*self.CONTRACTS:.2f}"
        )
        log_signal(self.cfg.name, self.cfg.symbol, f"WHEEL_{opt_type}_STO",
                   price=info["strike"], reason=reason,
                   data={"occ": sym, "strike": info["strike"], "delta": info["delta"],
                         "limit": limit, "expiry": expiry.date().isoformat()})

        if not market_open:
            log_signal(self.cfg.name, self.cfg.symbol, "DRY_RUN",
                       reason="market closed; order not submitted")
            self._snapshot()
            return

        try:
            order = submit_option_limit_order(
                self.client, sym, self.CONTRACTS, OrderSide.SELL, limit_price=limit,
            )
            # Don't wait for fill — limit may sit unfilled
            log_fill(self.cfg.name, order)
        except Exception as e:
            log_signal(self.cfg.name, self.cfg.symbol, "OPTIONS_ORDER_REJECTED",
                       reason=f"{e!r}. Check options level on paper account.")
        self._snapshot()

    def _do_open(self):
        return
