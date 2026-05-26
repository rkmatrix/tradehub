"""
Opening Range Scalping Bot -- Main Execution Runner
Standalone execution loop with market-hours scheduling, pre-market prep,
real-time 1m bar consumption, multi-agent decision, Alpaca execution,
exit management, daily summary, and full safety integration.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import time
import traceback
from datetime import datetime, timedelta, time as dtime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

runner_dir = Path(__file__).parent
project_root = runner_dir.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

import yaml
import numpy as np

from tools.env_loader import ensure_env_loaded
ensure_env_loaded()

from ai.market.market_clock import MarketClock
from ai.strategies.opening_range_strategy import OpeningRangeStrategy, ORTradeSignal
from ai.strategies.or_intelligence.smart_exit import SmartExitManager, ExitAction
from ai.strategies.or_intelligence.adaptive_engine import AdaptiveEngine, TradeRecord
from ai.strategies.or_intelligence import or_notifications as notify

ET = ZoneInfo("America/New_York")

LOG_DIR = project_root / "data" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "opening_range_bot.log"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("ORRunner")


def load_config() -> dict:
    cfg_path = project_root / "configs" / "opening_range.yaml"
    with open(cfg_path, "r") as f:
        raw = yaml.safe_load(f)
    return raw.get("opening_range", raw)


class AlpacaDataFetcher:
    """Fetches 1-minute bars from Alpaca REST API."""

    def __init__(self):
        self._client = None
        self._init_client()

    def _init_client(self):
        try:
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockBarsRequest
            from alpaca.data.timeframe import TimeFrame
            api_key = os.getenv("APCA_API_KEY_ID", os.getenv("ALPACA_API_KEY", ""))
            secret = os.getenv("APCA_API_SECRET_KEY", os.getenv("ALPACA_API_SECRET", ""))
            if api_key and secret:
                self._client = StockHistoricalDataClient(api_key, secret)
                logger.info("Alpaca data client initialized")
            else:
                logger.warning("No Alpaca credentials; will use yfinance fallback")
        except ImportError:
            logger.warning("alpaca-py not installed; will use yfinance fallback")

    def get_latest_bars(self, symbols: List[str], minutes_back: int = 2) -> Dict[str, list]:
        if self._client:
            return self._fetch_alpaca(symbols, minutes_back)
        return self._fetch_yfinance(symbols)

    def _fetch_alpaca(self, symbols: List[str], minutes_back: int) -> Dict[str, list]:
        try:
            from alpaca.data.requests import StockBarsRequest
            from alpaca.data.timeframe import TimeFrame

            now = datetime.now(ET)
            start = now - timedelta(minutes=minutes_back + 1)

            request = StockBarsRequest(
                symbol_or_symbols=symbols,
                timeframe=TimeFrame.Minute,
                start=start,
                end=now,
            )
            barset = self._client.get_stock_bars(request)
            result = {}
            for sym in symbols:
                bars = barset.get(sym, []) if hasattr(barset, 'get') else []
                if hasattr(barset, 'data'):
                    bars = barset.data.get(sym, [])
                result[sym] = [
                    {
                        "open": float(b.open),
                        "high": float(b.high),
                        "low": float(b.low),
                        "close": float(b.close),
                        "volume": int(b.volume),
                        "timestamp": b.timestamp,
                    }
                    for b in bars
                ]
            return result
        except Exception as e:
            logger.error("Alpaca bar fetch failed: %s", e)
            return self._fetch_yfinance(symbols)

    def _fetch_yfinance(self, symbols: List[str]) -> Dict[str, list]:
        result = {}
        try:
            import yfinance as yf
            for sym in symbols:
                ticker = yf.Ticker(sym)
                df = ticker.history(period="1d", interval="1m")
                if df is not None and not df.empty:
                    df.columns = [c.lower() for c in df.columns]
                    bars = []
                    for idx, row in df.iterrows():
                        bars.append({
                            "open": float(row["open"]),
                            "high": float(row["high"]),
                            "low": float(row["low"]),
                            "close": float(row["close"]),
                            "volume": int(row.get("volume", 0)),
                            "timestamp": idx,
                        })
                    result[sym] = bars
        except Exception as e:
            logger.error("yfinance fallback failed: %s", e)
        return result


class AlpacaBrokerWrapper:
    """Wraps Alpaca broker for order submission."""

    def __init__(self):
        self._broker = None
        self._account_equity = 0.0
        self._init_broker()

    def _init_broker(self):
        try:
            from ai.execution.broker_alpaca_live import AlpacaClient
            self._broker = AlpacaClient()
            logger.info("Alpaca broker initialized")
        except Exception as e:
            logger.warning("Broker init failed: %s -- will run in dry-run mode", e)

    def get_account_equity(self) -> float:
        if self._broker is None:
            return 100000.0
        try:
            acct = self._broker.get_account()
            self._account_equity = float(acct.get("equity", 100000))
            return self._account_equity
        except Exception as e:
            logger.error("Failed to get account: %s", e)
            return self._account_equity or 100000.0

    def get_positions(self) -> Dict[str, Any]:
        if self._broker is None:
            return {}
        try:
            return self._broker.get_open_position_map()
        except Exception:
            return {}

    def submit_order(self, symbol: str, side: str, qty: float, order_type: str = "market") -> Optional[dict]:
        if self._broker is None:
            logger.info("[DRY-RUN] Would submit %s %s %.0f shares %s", order_type, side, qty, symbol)
            return {"status": "dry_run", "symbol": symbol, "side": side, "qty": qty}

        try:
            order = {
                "symbol": symbol,
                "side": side.lower(),
                "qty": int(qty),
                "type": order_type,
                "time_in_force": "day",
            }
            result = self._broker.place_order(order)
            logger.info("Order submitted: %s %s %d %s -> %s", side, symbol, qty, order_type, result)
            return result
        except Exception as e:
            logger.error("Order submission failed: %s", e)
            return None

    def get_last_price(self, symbol: str) -> float:
        if self._broker is None:
            return 0.0
        try:
            return self._broker.get_last_price(symbol) or 0.0
        except Exception:
            return 0.0


class OpeningRangeRunner:
    """Main execution loop for the Opening Range Bot."""

    def __init__(self):
        self.config = load_config()
        self.symbols: List[str] = self.config.get("symbols", [])
        self.corr_symbols: List[str] = self.config.get("correlation_symbols", [])
        self.all_symbols = list(set(self.symbols + self.corr_symbols))

        self.market_clock = MarketClock()
        self.data_fetcher = AlpacaDataFetcher()
        self.broker = AlpacaBrokerWrapper()
        self.strategy = OpeningRangeStrategy(self.config)
        self.exit_manager = SmartExitManager(self.config)
        self.adaptive = AdaptiveEngine(self.config)
        self.adaptive.initialize_params(self.config)

        self.poll_interval: int = self.config.get("poll_interval_seconds", 15)
        self.close_by: dtime = dtime(15, 55)
        close_str = self.config.get("close_positions_by", "15:55")
        if close_str:
            parts = close_str.split(":")
            self.close_by = dtime(int(parts[0]), int(parts[1]))

        self._last_bar_timestamps: Dict[str, Any] = {}
        self._trade_signals: Dict[str, ORTradeSignal] = {}
        self._consecutive_errors = 0
        self._running = True
        self._session_active = False
        self._premarket_done = False

        params = self.adaptive.get_current_params()
        if params:
            self.strategy.set_adaptive_params(params)
            logger.info("Loaded adaptive params: %s", params)

        signal.signal(signal.SIGINT, self._handle_shutdown)
        signal.signal(signal.SIGTERM, self._handle_shutdown)

    def _handle_shutdown(self, signum, frame):
        logger.info("Shutdown signal received -- closing positions and saving state...")
        self._running = False

    def run(self):
        logger.info("=" * 70)
        logger.info("  OPENING RANGE SCALPING BOT -- STARTING")
        logger.info("  Symbols: %s", self.symbols)
        logger.info("  Mode: %s", os.getenv("MODE", "PAPER"))
        logger.info("=" * 70)
        notify.send_bot_status("Bot starting up. Mode: " + os.getenv("MODE", "PAPER"))

        while self._running:
            try:
                self._daily_loop()
            except KeyboardInterrupt:
                logger.info("Keyboard interrupt -- shutting down")
                break
            except Exception as e:
                self._consecutive_errors += 1
                logger.error("Main loop error (%d): %s\n%s",
                             self._consecutive_errors, e, traceback.format_exc())
                if self._consecutive_errors >= 5:
                    logger.critical("5 consecutive errors -- activating kill switch")
                    notify.send_bot_status("KILL SWITCH: 5 consecutive errors. Bot halted.")
                    break
                time.sleep(60)

        self._shutdown()

    def _daily_loop(self):
        now_et = datetime.now(ET)

        if not self._is_trading_day(now_et):
            next_open = self._next_trading_day(now_et)
            sleep_sec = (next_open - now_et).total_seconds()
            logger.info("Not a trading day. Sleeping until %s (%.0f hours)",
                        next_open, sleep_sec / 3600)
            self._safe_sleep(min(sleep_sec, 3600))
            return

        pre_start = now_et.replace(
            hour=self.config.get("premarket_start_hour", 9),
            minute=self.config.get("premarket_start_minute", 0),
            second=0, microsecond=0,
        )
        if now_et < pre_start:
            sleep_sec = (pre_start - now_et).total_seconds()
            logger.info("Sleeping until pre-market prep at %s", pre_start.strftime("%H:%M"))
            self._safe_sleep(min(sleep_sec, 600))
            return

        if not self._premarket_done:
            self._run_premarket()
            self._premarket_done = True

        market_open = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        if now_et < market_open:
            sleep_sec = (market_open - now_et).total_seconds()
            logger.info("Pre-market done. Waiting for market open at 9:30 AM ET (%.0f sec)", sleep_sec)
            self._safe_sleep(min(sleep_sec, 60))
            return

        if not self._session_active:
            self._start_session()

        close_time = now_et.replace(
            hour=self.close_by.hour, minute=self.close_by.minute,
            second=0, microsecond=0,
        )
        if now_et >= close_time:
            self._end_session()
            return

        self._tick()

        self._safe_sleep(self.poll_interval)

    def _run_premarket(self):
        logger.info("Running pre-market analysis...")
        try:
            contexts = self.strategy.run_premarket()
            for sym, ctx in contexts.items():
                logger.info("  %s: bias=%s trend=%s regime=%s tradeable=%s",
                            sym, ctx.bias, ctx.htf_15m_trend, ctx.macro_regime, ctx.tradeable)

            skip_list = [s for s in self.symbols if self.adaptive.should_skip_symbol(s)]
            if skip_list:
                logger.info("Adaptive learning: skipping symbols with <40%% win rate: %s", skip_list)
        except Exception as e:
            logger.error("Pre-market analysis failed: %s", e)

    def _start_session(self):
        logger.info("Market open -- starting trading session")
        self._session_active = True

        equity = self.broker.get_account_equity()
        self.strategy.set_account_equity(equity)

        positions = self.broker.get_positions()
        self.strategy.set_open_positions(len(positions))

        self.strategy.reset_daily()
        self.strategy.on_market_open()

        for sym in self.all_symbols:
            self._last_bar_timestamps[sym] = None

        self._consecutive_errors = 0
        logger.info("Session started. Equity: $%.2f, Existing positions: %d",
                     equity, len(positions))

    def _tick(self):
        now_et = datetime.now(ET)
        current_time = now_et.time()

        try:
            bar_data = self.data_fetcher.get_latest_bars(self.all_symbols, minutes_back=2)
        except Exception as e:
            logger.error("Bar fetch failed: %s", e)
            self._consecutive_errors += 1
            return

        self._consecutive_errors = 0

        for sym in self.all_symbols:
            bars = bar_data.get(sym, [])
            if not bars:
                continue

            bar = bars[-1]

            bar_ts = bar.get("timestamp")
            if bar_ts and bar_ts == self._last_bar_timestamps.get(sym):
                continue
            self._last_bar_timestamps[sym] = bar_ts

            if sym in self.symbols:
                if self.adaptive.should_skip_symbol(sym):
                    continue

                signal_result = self.strategy.on_bar(sym, bar, current_time)

                if signal_result:
                    self._execute_signal(signal_result)

            else:
                self.strategy.range_engine.add_bar(sym, bar)
                self.strategy.breakout_detector.record_bar(sym, bar)

        self._check_exits(bar_data, current_time)

    def _execute_signal(self, sig: ORTradeSignal):
        if sig.setup_grade == "F":
            logger.info("Skipping F-grade setup for %s", sig.symbol)
            return

        side = "buy" if sig.direction == "LONG" else "sell"
        result = self.broker.submit_order(sig.symbol, side, sig.position_size)

        if result is None:
            logger.error("Order submission failed for %s", sig.symbol)
            return

        self.exit_manager.open_position(
            symbol=sig.symbol,
            direction=sig.direction,
            entry_price=sig.entry_price,
            stop_loss=sig.stop_loss,
            total_shares=sig.position_size,
        )

        self._trade_signals[sig.symbol] = sig

        equity = self.broker.get_account_equity()
        risk_pct = sig.risk_amount / equity if equity > 0 else 0

        agents_agreed = 0
        agents_total = 0
        if sig.agent_decision:
            agents_total = len(sig.agent_decision.votes)
            target_action = "BUY" if sig.direction == "LONG" else "SELL"
            agents_agreed = sum(1 for v in sig.agent_decision.votes if v.action == target_action)

        if self.config.get("telegram_on_entry", True):
            notify.send_trade_entry_alert(
                symbol=sig.symbol,
                direction=sig.direction,
                entry_price=sig.entry_price,
                stop_loss=sig.stop_loss,
                target_t1=sig.take_profit_t1,
                target_t2=sig.take_profit_t2,
                setup_grade=sig.setup_grade,
                confidence=sig.confidence,
                agents_agreed=agents_agreed,
                agents_total=agents_total,
                regime=sig.premarket_ctx.macro_regime if sig.premarket_ctx else "UNKNOWN",
                htf_trend=sig.premarket_ctx.htf_15m_trend if sig.premarket_ctx else "UNKNOWN",
                risk_dollars=sig.risk_amount,
                risk_pct=risk_pct,
                position_size=sig.position_size,
            )

        logger.info(
            "TRADE ENTERED: %s %s @ %.2f, stop=%.2f, grade=%s, conf=%.2f, size=%.0f",
            sig.symbol, sig.direction, sig.entry_price, sig.stop_loss,
            sig.setup_grade, sig.confidence, sig.position_size,
        )

    def _check_exits(self, bar_data: Dict[str, list], current_time: dtime):
        for sym in list(self.exit_manager.get_all_positions().keys()):
            bars = bar_data.get(sym, [])
            if not bars:
                continue
            bar = bars[-1]

            vwap = self.strategy.range_engine.get_session_vwap(sym)
            actions = self.exit_manager.check_exits(sym, bar, session_vwap=vwap)

            for action in actions:
                self._process_exit_action(action, bar)

    def _process_exit_action(self, action: ExitAction, bar: dict):
        if action.action_type == "MOVE_STOP" or action.action_type == "TIGHTEN_TRAIL":
            logger.info("Exit update %s: %s -- %s", action.symbol, action.action_type, action.reason)
            return

        if action.shares_to_close <= 0:
            return

        sig = self._trade_signals.get(action.symbol)
        if sig is None:
            return

        if sig.direction == "LONG":
            close_side = "sell"
        else:
            close_side = "buy"

        self.broker.submit_order(action.symbol, close_side, action.shares_to_close)

        pnl = (action.exit_price - sig.entry_price) * action.shares_to_close
        if sig.direction == "SHORT":
            pnl = (sig.entry_price - action.exit_price) * action.shares_to_close

        pnl_pct = pnl / (sig.entry_price * action.shares_to_close) * 100 if sig.entry_price > 0 else 0
        r_mult = (action.exit_price - sig.entry_price) / sig.risk_amount * sig.position_size if sig.risk_amount > 0 else 0
        if sig.direction == "SHORT":
            r_mult = (sig.entry_price - action.exit_price) / (sig.risk_amount / sig.position_size) if sig.risk_amount > 0 else 0

        pos = self.exit_manager.get_position(action.symbol)
        remaining = pos.remaining_shares if pos else 0

        hold_bars = pos.bars_since_entry if pos else 0

        if self.config.get("telegram_on_exit", True):
            notify.send_trade_exit_alert(
                symbol=action.symbol,
                direction=sig.direction,
                entry_price=sig.entry_price,
                exit_price=action.exit_price,
                pnl=pnl,
                pnl_pct=pnl_pct,
                r_multiple=r_mult,
                hold_minutes=hold_bars,
                exit_reason=action.reason,
                shares_closed=action.shares_to_close,
                shares_remaining=remaining,
            )

        if remaining <= 0:
            self.strategy.record_trade_exit(action.symbol, pnl, action.reason)
            self._record_adaptive(action.symbol, sig, action, pnl, r_mult, hold_bars)
            if action.symbol in self._trade_signals:
                del self._trade_signals[action.symbol]

        logger.info(
            "EXIT %s: %s %.0f shares @ %.2f, pnl=$%.2f (%.1fR), reason=%s",
            action.symbol, action.action_type, action.shares_to_close,
            action.exit_price, pnl, r_mult, action.reason,
        )

    def _record_adaptive(
        self, symbol: str, sig: ORTradeSignal, action: ExitAction,
        pnl: float, r_mult: float, hold_bars: int,
    ):
        now = datetime.utcnow()
        pm = sig.premarket_ctx

        agents_agreed = 0
        agents_total = 0
        if sig.agent_decision:
            agents_total = len(sig.agent_decision.votes)
            target = "BUY" if sig.direction == "LONG" else "SELL"
            agents_agreed = sum(1 for v in sig.agent_decision.votes if v.action == target)

        record = TradeRecord(
            symbol=symbol,
            direction=sig.direction,
            entry_price=sig.entry_price,
            exit_price=action.exit_price,
            pnl=pnl,
            r_multiple=r_mult,
            setup_grade=sig.setup_grade,
            entry_time=sig.timestamp.isoformat(),
            exit_time=now.isoformat(),
            exit_reason=action.reason,
            conviction=sig.breakout_signal.conviction_score if sig.breakout_signal else 0,
            fake_prob=sig.breakout_signal.fake_breakout_probability if sig.breakout_signal else 0,
            htf_trend=pm.htf_15m_trend if pm else "UNKNOWN",
            macro_regime=pm.macro_regime if pm else "UNKNOWN",
            volume_surge=sig.breakout_signal.volume_surge_ratio if sig.breakout_signal else 0,
            correlation_confirmed=sig.breakout_signal.correlation_confirmed if sig.breakout_signal else False,
            agents_agreed=agents_agreed,
            agents_total=agents_total,
            hold_bars=hold_bars,
            date=now.strftime("%Y-%m-%d"),
        )

        adjustments = self.adaptive.record_trade(record)
        if adjustments:
            logger.info("Adaptive adjustments: %s", adjustments)
            params = self.adaptive.get_current_params()
            self.strategy.set_adaptive_params(params)

    def _end_session(self):
        logger.info("Session ending -- closing remaining positions")

        current_prices = {}
        for sym in list(self.exit_manager.get_all_positions().keys()):
            price = self.broker.get_last_price(sym)
            if price > 0:
                current_prices[sym] = price

        close_actions = self.exit_manager.close_all(current_prices)
        for action in close_actions:
            self._process_exit_action(action, {
                "open": action.exit_price, "high": action.exit_price,
                "low": action.exit_price, "close": action.exit_price, "volume": 0,
            })

        self._send_daily_summary()

        self._session_active = False
        self._premarket_done = False

        next_open = self._next_trading_day(datetime.now(ET))
        sleep_sec = (next_open - datetime.now(ET)).total_seconds()
        sleep_sec = max(sleep_sec - 3600, 60)
        logger.info("Session ended. Next wake-up in %.0f hours", sleep_sec / 3600)
        self._safe_sleep(min(sleep_sec, 3600))

    def _send_daily_summary(self):
        if not self.config.get("telegram_daily_summary", True):
            return

        now = datetime.now(ET)
        summary = self.strategy.get_daily_summary()
        learning = self.adaptive.get_daily_learning_summary()
        rolling = self.adaptive.get_rolling_stats(20)
        equity = self.broker.get_account_equity()

        trades_today = learning.get("trades_today", 0)
        wins = learning.get("wins_today", 0)
        losses = learning.get("losses_today", 0)
        daily_pnl = learning.get("pnl_today", 0)
        daily_pnl_pct = (daily_pnl / equity * 100) if equity > 0 else 0

        adjustments = learning.get("adjustments_today", [])
        skip_syms = learning.get("symbols_to_skip", [])
        if skip_syms:
            adjustments.append(f"Symbols below 40% win rate: {', '.join(skip_syms)}")

        notify.send_daily_summary(
            date_str=now.strftime("%A %b %d, %Y"),
            total_trades=trades_today,
            wins=wins,
            losses=losses,
            daily_pnl=daily_pnl,
            daily_pnl_pct=daily_pnl_pct,
            rolling_stats=rolling,
            learning_updates=adjustments if adjustments else None,
            equity=equity,
            mode=os.getenv("MODE", "PAPER"),
        )

    def _shutdown(self):
        logger.info("Shutting down gracefully...")
        current_prices = {}
        for sym in list(self.exit_manager.get_all_positions().keys()):
            price = self.broker.get_last_price(sym)
            if price > 0:
                current_prices[sym] = price

        if current_prices:
            close_actions = self.exit_manager.close_all(current_prices)
            for action in close_actions:
                self._process_exit_action(action, {
                    "open": action.exit_price, "high": action.exit_price,
                    "low": action.exit_price, "close": action.exit_price, "volume": 0,
                })

        notify.send_bot_status("Bot shutting down gracefully.")
        logger.info("Shutdown complete.")

    def _is_trading_day(self, dt: datetime) -> bool:
        return dt.weekday() < 5

    def _next_trading_day(self, dt: datetime) -> datetime:
        next_day = dt + timedelta(days=1)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        return next_day.replace(hour=8, minute=30, second=0, microsecond=0)

    def _safe_sleep(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end and self._running:
            time.sleep(min(5.0, end - time.time()))


if __name__ == "__main__":
    runner = OpeningRangeRunner()
    runner.run()
