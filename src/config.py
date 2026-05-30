import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


@dataclass
class MT5Config:
    login: int = int(os.getenv("MT5_LOGIN", "0"))
    password: str = os.getenv("MT5_PASSWORD", "")
    server: str = os.getenv("MT5_SERVER", "")
    path: str = os.getenv("MT5_TERMINAL_PATH", "")


@dataclass
class OANDAConfig:
    account_id: str = os.getenv("OANDA_ACCOUNT_ID", "")
    access_token: str = os.getenv("OANDA_ACCESS_TOKEN", "")
    environment: str = os.getenv("OANDA_ENVIRONMENT", "practice")


@dataclass
class StrategyConfig:
    symbol_mt5: str = "XAUUSD"
    symbol_oanda: str = "XAU_USD"

    # Timeframes
    tf_entry: str = "M5"
    tf_trend: str = "H1"

    # EMA crossover
    ema_fast: int = 8
    ema_slow: int = 21
    ema_trend: int = 50

    # SuperTrend
    st_period: int = 10
    st_multiplier: float = 3.0

    # RSI
    rsi_period: int = 14
    rsi_long_min: float = 40.0
    rsi_long_max: float = 65.0
    rsi_short_min: float = 35.0
    rsi_short_max: float = 60.0

    # MACD
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9

    # ATR-based exits
    atr_period: int = 14
    sl_atr_mult: float = 1.0
    tp_atr_mult: float = 2.0
    trail_activate_atr: float = 1.0
    trail_distance_atr: float = 0.5

    # Session filter (UTC hours)
    london_open: int = 7
    london_close: int = 12
    ny_open: int = 12
    ny_close: int = 17

    # Max spread in price units (e.g. 0.50 = 50 cents on gold)
    max_spread: float = 0.50

    # Bars to fetch for calculations
    bars_entry: int = 200
    bars_trend: int = 100


@dataclass
class RiskConfig:
    risk_per_trade: float = float(os.getenv("RISK_PER_TRADE", "0.015"))
    max_daily_loss: float = float(os.getenv("MAX_DAILY_LOSS", "0.04"))
    max_trades_per_day: int = int(os.getenv("MAX_TRADES_PER_DAY", "6"))
    max_open_positions: int = 2
    min_balance: float = 100.0
    contract_size: float = 100.0  # XAUUSD: 1 lot = 100 oz
    min_lot: float = 0.01
    max_lot: float = 5.0
    lot_step: float = 0.01


@dataclass
class BotConfig:
    broker: str = os.getenv("BROKER", "mt5")
    mode: str = os.getenv("TRADING_MODE", "paper")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    log_file: str = "logs/bot.log"
    trades_file: str = "logs/trades.json"
    check_interval: int = 10  # seconds

    mt5: MT5Config = field(default_factory=MT5Config)
    oanda: OANDAConfig = field(default_factory=OANDAConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)

    @property
    def is_paper(self) -> bool:
        return self.mode == "paper"

    @property
    def symbol(self) -> str:
        return self.strategy.symbol_mt5 if self.broker == "mt5" else self.strategy.symbol_oanda
