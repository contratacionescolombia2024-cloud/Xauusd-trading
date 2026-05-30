"""Scalping strategy engine for XAUUSD."""

import logging
from datetime import datetime, timezone
from typing import Dict, Tuple

import pandas as pd

from src.config import StrategyConfig, RiskConfig
from src.indicators import get_all_indicators

logger = logging.getLogger("xauusd_bot")


class ScalpingStrategy:
    """Multi-filter scalping strategy for XAUUSD.

    Entry requires confluence of:
      - EMA crossover (8/21) on M5
      - Price above/below EMA50 on H1 (trend filter)
      - SuperTrend direction on M5
      - RSI in valid range on M5
      - MACD histogram positive/negative on M5
      - Active trading session (London or NY)
    """

    def __init__(self, config: StrategyConfig):
        self.config = config

    # ------------------------------------------------------------------
    # Main analysis method
    # ------------------------------------------------------------------

    def analyze(self, df_m5: pd.DataFrame, df_h1: pd.DataFrame) -> Dict:
        """Analyse multi-timeframe data and return a trading signal.

        Returns:
            {
                'signal': 'BUY' | 'SELL' | 'NONE',
                'confidence': 0-100,
                'reason': str,
                'atr': float,
            }
        """
        empty_signal = {"signal": "NONE", "confidence": 0, "reason": "insufficient data", "atr": 0.0}

        if df_m5 is None or df_m5.empty or len(df_m5) < 50:
            return {**empty_signal, "reason": "not enough M5 bars"}
        if df_h1 is None or df_h1.empty or len(df_h1) < 55:
            return {**empty_signal, "reason": "not enough H1 bars"}

        try:
            df_m5 = get_all_indicators(df_m5)
            df_h1 = get_all_indicators(df_h1)

            latest = df_m5.iloc[-1]
            prev = df_m5.iloc[-2]
            prev2 = df_m5.iloc[-3] if len(df_m5) >= 3 else prev

            latest_h1 = df_h1.iloc[-1]

            atr = float(latest.get("atr14", 0))
            if atr == 0:
                return {**empty_signal, "reason": "ATR is zero"}

            # -- Session filter (shared) --
            session_ok = self.is_session_active()

            # -------------------------------------------------------
            # BUY conditions
            # -------------------------------------------------------
            buy_filters: Dict[str, bool] = {}

            # 1. EMA 8 crossed above EMA 21 in last 3 bars
            crossover_up = self._ema_crossover_up(df_m5)
            buy_filters["ema_crossover_up"] = crossover_up

            # 2. Price above EMA50 on H1
            buy_filters["price_above_h1_ema50"] = (
                latest_h1["close"] > latest_h1["ema50"]
                if "ema50" in latest_h1.index
                else False
            )

            # 3. SuperTrend UP on M5
            buy_filters["supertrend_up"] = int(latest.get("st_direction", 0)) == 1

            # 4. RSI in [40, 65]
            rsi = float(latest.get("rsi14", 50))
            buy_filters["rsi_ok"] = self.config.rsi_long_min <= rsi <= self.config.rsi_long_max

            # 5. MACD histogram positive
            buy_filters["macd_positive"] = float(latest.get("macd_hist", 0)) > 0

            # 6. Session active
            buy_filters["session_active"] = session_ok

            # -------------------------------------------------------
            # SELL conditions
            # -------------------------------------------------------
            sell_filters: Dict[str, bool] = {}

            # 1. EMA 8 crossed below EMA 21 in last 3 bars
            crossover_down = self._ema_crossover_down(df_m5)
            sell_filters["ema_crossover_down"] = crossover_down

            # 2. Price below EMA50 on H1
            sell_filters["price_below_h1_ema50"] = (
                latest_h1["close"] < latest_h1["ema50"]
                if "ema50" in latest_h1.index
                else False
            )

            # 3. SuperTrend DOWN on M5
            sell_filters["supertrend_down"] = int(latest.get("st_direction", 0)) == -1

            # 4. RSI in [35, 60]
            sell_filters["rsi_ok"] = self.config.rsi_short_min <= rsi <= self.config.rsi_short_max

            # 5. MACD histogram negative
            sell_filters["macd_negative"] = float(latest.get("macd_hist", 0)) < 0

            # 6. Session active
            sell_filters["session_active"] = session_ok

            buy_score = sum(buy_filters.values())
            sell_score = sum(sell_filters.values())
            total_filters = len(buy_filters)  # 6

            # Confidence: each filter worth ~16.67 points; round to nearest int
            buy_confidence = round((buy_score / total_filters) * 100)
            sell_confidence = round((sell_score / total_filters) * 100)

            # Determine signal
            if buy_score == total_filters:
                reason = "All BUY filters passed: " + ", ".join(
                    k for k, v in buy_filters.items() if v
                )
                return {
                    "signal": "BUY",
                    "confidence": buy_confidence,
                    "reason": reason,
                    "atr": atr,
                }
            elif sell_score == total_filters:
                reason = "All SELL filters passed: " + ", ".join(
                    k for k, v in sell_filters.items() if v
                )
                return {
                    "signal": "SELL",
                    "confidence": sell_confidence,
                    "reason": reason,
                    "atr": atr,
                }
            else:
                # Build reason string for transparency
                buy_failed = [k for k, v in buy_filters.items() if not v]
                sell_failed = [k for k, v in sell_filters.items() if not v]
                reason = (
                    f"No signal | BUY missing: {buy_failed} | SELL missing: {sell_failed} "
                    f"| RSI={rsi:.1f}"
                )
                # Return highest partial confidence for observability
                best_conf = max(buy_confidence, sell_confidence)
                return {
                    "signal": "NONE",
                    "confidence": best_conf,
                    "reason": reason,
                    "atr": atr,
                }

        except Exception as exc:
            logger.error("Strategy analyze error: %s", exc, exc_info=True)
            return {**empty_signal, "reason": f"error: {exc}"}

    # ------------------------------------------------------------------
    # Session filter
    # ------------------------------------------------------------------

    def is_session_active(self) -> bool:
        """Return True if current UTC time falls within London or NY session."""
        now_utc = datetime.now(timezone.utc)
        hour = now_utc.hour

        london = self.config.london_open <= hour < self.config.london_close
        ny = self.config.ny_open <= hour < self.config.ny_close
        return london or ny

    # ------------------------------------------------------------------
    # Position sizing
    # ------------------------------------------------------------------

    def calculate_position_size(
        self,
        balance: float,
        atr: float,
        risk_pct: float,
        min_lot: float = 0.01,
        max_lot: float = 5.0,
    ) -> float:
        """Calculate position size based on ATR risk model.

        For OANDA (units of XAU):
            units = (balance * risk_pct) / (atr * 100)
        For MT5 (lots):
            lots = (balance * risk_pct) / (atr * 100)

        Clamped between min_lot and max_lot.
        """
        if atr <= 0 or balance <= 0:
            return min_lot

        try:
            size = (balance * risk_pct) / (atr * 100)
            size = max(min_lot, min(max_lot, round(size, 2)))
            return size
        except Exception as exc:
            logger.error("calculate_position_size error: %s", exc)
            return min_lot

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _ema_crossover_up(self, df: pd.DataFrame) -> bool:
        """Return True if EMA8 crossed above EMA21 in the last 3 bars."""
        if "ema8" not in df.columns or "ema21" not in df.columns:
            return False
        if len(df) < 4:
            return False
        for i in range(-3, 0):
            cur = df.iloc[i]
            prev = df.iloc[i - 1]
            if prev["ema8"] <= prev["ema21"] and cur["ema8"] > cur["ema21"]:
                return True
        return False

    def _ema_crossover_down(self, df: pd.DataFrame) -> bool:
        """Return True if EMA8 crossed below EMA21 in the last 3 bars."""
        if "ema8" not in df.columns or "ema21" not in df.columns:
            return False
        if len(df) < 4:
            return False
        for i in range(-3, 0):
            cur = df.iloc[i]
            prev = df.iloc[i - 1]
            if prev["ema8"] >= prev["ema21"] and cur["ema8"] < cur["ema21"]:
                return True
        return False
