"""Risk management module for XAUUSD scalping bot."""

import logging
from typing import Dict, List, Optional, Tuple

from src.config import RiskConfig

logger = logging.getLogger("xauusd_bot")


class RiskManager:
    """Enforces position sizing and risk limits.

    Rules enforced:
    - Maximum trades per day
    - Maximum daily loss (as fraction of balance)
    - Maximum concurrent open positions
    - Minimum account balance
    - Spread check before entry
    - ATR-based stop loss and take profit
    - Trailing stop logic
    """

    def __init__(self, config: RiskConfig):
        self.config = config

    # ------------------------------------------------------------------
    # Pre-trade checks
    # ------------------------------------------------------------------

    def can_trade(
        self,
        account_info: Dict,
        trades_today: List[Dict],
        open_trades: Optional[List[Dict]] = None,
    ) -> Tuple[bool, str]:
        """Determine whether a new trade can be placed.

        Args:
            account_info: dict from connector.get_account_info()
            trades_today: list from connector.get_trades_today()
            open_trades: list from connector.get_open_trades() (optional)

        Returns:
            (allowed: bool, reason: str)
        """
        balance = account_info.get("balance", 0.0)
        open_count = account_info.get("open_trade_count", 0)

        # Use provided open_trades list length if available
        if open_trades is not None:
            open_count = len(open_trades)

        # 1. Minimum balance
        if balance < self.config.min_balance:
            return False, f"Balance {balance:.2f} below minimum {self.config.min_balance:.2f}"

        # 2. Max open positions
        if open_count >= self.config.max_open_positions:
            return False, f"Max open positions reached ({open_count}/{self.config.max_open_positions})"

        # 3. Max trades per day (count only entry trades)
        day_count = len(trades_today)
        if day_count >= self.config.max_trades_per_day:
            return False, f"Max daily trades reached ({day_count}/{self.config.max_trades_per_day})"

        # 4. Max daily loss
        daily_pnl = self.calculate_daily_pnl(trades_today)
        max_loss_amount = balance * self.config.max_daily_loss
        if daily_pnl <= -max_loss_amount:
            return False, (
                f"Daily loss limit hit: PnL={daily_pnl:.2f}, "
                f"limit={-max_loss_amount:.2f}"
            )

        return True, "OK"

    def check_spread(self, spread: float, max_spread: float) -> bool:
        """Return True if spread is within acceptable range."""
        if spread > max_spread:
            logger.warning(
                "Spread %.4f exceeds max %.4f — skipping entry", spread, max_spread
            )
            return False
        return True

    # ------------------------------------------------------------------
    # Trade levels
    # ------------------------------------------------------------------

    def get_trade_levels(
        self,
        current_price: float,
        side: str,
        atr: float,
    ) -> Tuple[float, float]:
        """Calculate stop loss and take profit prices.

        BUY:
            sl = price - atr * sl_multiplier
            tp = price + atr * tp_multiplier
        SELL:
            sl = price + atr * sl_multiplier
            tp = price - atr * tp_multiplier

        Returns:
            (stop_loss, take_profit)
        """
        sl_mult = self.config.sl_atr_mult if hasattr(self.config, "sl_atr_mult") else 1.0
        tp_mult = self.config.tp_atr_mult if hasattr(self.config, "tp_atr_mult") else 2.0

        if side == "BUY":
            stop_loss = round(current_price - atr * sl_mult, 5)
            take_profit = round(current_price + atr * tp_mult, 5)
        else:  # SELL
            stop_loss = round(current_price + atr * sl_mult, 5)
            take_profit = round(current_price - atr * tp_mult, 5)

        return stop_loss, take_profit

    # ------------------------------------------------------------------
    # Trailing stop
    # ------------------------------------------------------------------

    def should_trail_stop(
        self,
        trade: Dict,
        current_price: float,
        atr: float,
    ) -> Optional[float]:
        """Determine if trailing stop should be updated.

        Trail activates when price moves `trail_activate_atr` ATRs in profit.
        Trail distance is `trail_distance_atr` ATRs from current price.

        Returns new stop_loss price if trail should move, else None.
        """
        trail_activate = getattr(self.config, "trail_activate_atr", 1.0)
        trail_distance = getattr(self.config, "trail_distance_atr", 0.5)

        side = trade.get("side", "BUY")
        open_price = float(trade.get("open_price", current_price))
        current_sl = float(trade.get("stop_loss", 0))

        try:
            if side == "BUY":
                profit_distance = current_price - open_price
                if profit_distance < atr * trail_activate:
                    return None  # not yet in enough profit
                new_sl = round(current_price - atr * trail_distance, 5)
                if current_sl == 0 or new_sl > current_sl:
                    return new_sl
            else:  # SELL
                profit_distance = open_price - current_price
                if profit_distance < atr * trail_activate:
                    return None
                new_sl = round(current_price + atr * trail_distance, 5)
                if current_sl == 0 or new_sl < current_sl:
                    return new_sl
        except Exception as exc:
            logger.error("should_trail_stop error: %s", exc)

        return None

    # ------------------------------------------------------------------
    # Daily P&L
    # ------------------------------------------------------------------

    def calculate_daily_pnl(self, trades_today: List[Dict]) -> float:
        """Sum realized and unrealized P&L from today's trades.

        Handles both OANDA and MT5 trade dict formats.
        """
        total = 0.0
        for t in trades_today:
            total += float(t.get("realized_pl", 0.0))
            total += float(t.get("unrealized_pl", 0.0))
        return round(total, 2)
