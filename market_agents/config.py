from dataclasses import dataclass


@dataclass(frozen=True)
class BacktestConfig:
    start: str = "2015-01-01"
    end: str = "2025-12-31"
    starting_cash: float = 100_000.0  # use a realistic notional for stat comparison; live capital is separate
    commission_per_trade: float = 0.0  # most brokers $0 on stocks; we add slippage instead
    slippage_bps: float = 1.0          # 1 bp per side on liquid ETFs is realistic


@dataclass(frozen=True)
class LiveConfig:
    paper: bool = True
    live_capital: float = 100.0        # actual money the user is willing to risk
    max_position_pct: float = 0.20     # never risk >20% of equity in one position
    daily_loss_kill_pct: float = 0.02  # halt if down 2% in a day
    weekly_loss_kill_pct: float = 0.05


UNIVERSE_LIQUID_ETF = ["SPY", "QQQ", "IWM"]
UNIVERSE_MEGA_CAP = ["AAPL", "MSFT", "NVDA", "TSLA", "AMZN"]

RISK_FREE_RATE = 0.045  # annualized, for Sharpe + BS pricing
