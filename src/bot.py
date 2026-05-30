"""Main trading bot orchestrator for XAUUSD scalping."""

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from src.config import BotConfig
from src.risk_manager import RiskManager
from src.strategy import ScalpingStrategy

logger = logging.getLogger("xauusd_bot")


class TradingBot:
    """Orchestrates connectors, strategy and risk management.

    State dict (self.state) is consumed by Dashboard for display.
    """

    def __init__(
        self,
        mode: str = "paper",
        broker: str = "oanda",
        use_dashboard: bool = False,
    ):
        self.config = BotConfig(broker=broker, mode=mode)
        self.mode = mode
        self.broker = broker
        self.use_dashboard = use_dashboard

        self._setup_logging()

        self.connector = self._create_connector()
        self.strategy = ScalpingStrategy(self.config.strategy)
        self.risk_manager = RiskManager(self.config.risk)

        self.stop_event = threading.Event()
        self.dashboard = None

        # Shared state dict for dashboard
        self.state: Dict = {
            "broker": broker,
            "mode": mode,
            "connected": False,
            "account": {},
            "signal": {"signal": "NONE", "confidence": 0, "reason": "starting", "atr": 0.0},
            "open_trades": [],
            "trades_today": [],
            "daily_pnl": 0.0,
            "session_active": False,
            "indicators": {},
            "logs": [],
        }

        # Ensure logs directory exists
        os.makedirs("logs", exist_ok=True)

    # ------------------------------------------------------------------
    # Setup helpers
    # ------------------------------------------------------------------

    def _setup_logging(self) -> None:
        from src.logger import setup_logger

        setup_logger(
            "xauusd_bot",
            log_file=self.config.log_file,
            level=self.config.log_level,
        )

    def _create_connector(self):
        if self.broker == "oanda":
            from src.connectors.oanda_connector import OANDAConnector

            return OANDAConnector(
                account_id=self.config.oanda.account_id,
                access_token=self.config.oanda.access_token,
                environment=self.config.oanda.environment,
            )
        else:
            from src.connectors.mt5_connector import MT5Connector

            return MT5Connector(
                login=self.config.mt5.login,
                password=self.config.mt5.password,
                server=self.config.mt5.server,
                path=self.config.mt5.path,
            )

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Main loop. Connects, then ticks every check_interval seconds."""
        logger.info(
            "TradingBot starting | broker=%s | mode=%s | dashboard=%s",
            self.broker,
            self.mode,
            self.use_dashboard,
        )

        # Optional dashboard
        if self.use_dashboard:
            try:
                from src.dashboard import Dashboard

                self.dashboard = Dashboard()
                self.dashboard.start()
            except Exception as exc:
                logger.warning("Dashboard init failed: %s", exc)
                self.dashboard = None

        # Connect
        connected = self.connector.connect()
        self.state["connected"] = connected

        if not connected:
            logger.error("Failed to connect to %s — exiting", self.broker)
            return

        logger.info("Connected. Starting main loop (interval=%ds)", self.config.check_interval)

        try:
            while not self.stop_event.is_set():
                try:
                    self.tick()
                except KeyboardInterrupt:
                    break
                except Exception as exc:
                    logger.error("Tick error: %s", exc, exc_info=True)
                    self._add_log(f"ERROR: {exc}")

                # Update dashboard
                if self.dashboard is not None:
                    try:
                        self.dashboard.update(self.state)
                    except Exception:
                        pass

                self.stop_event.wait(timeout=self.config.check_interval)

        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def tick(self) -> None:
        """One iteration of the trading loop."""
        # 1. Verify connection
        if not self.connector.is_connected():
            logger.warning("Connector not connected — attempting reconnect")
            if not self.connector.connect():
                self.state["connected"] = False
                return
            self.state["connected"] = True

        symbol = self.config.symbol

        # 2. Current price & spread check
        price_info = self.connector.get_current_price(symbol)
        if price_info["ask"] == 0:
            logger.warning("Received zero price — skipping tick")
            return

        spread_ok = self.risk_manager.check_spread(
            price_info["spread"], self.config.strategy.max_spread
        )

        # 3. Fetch candles
        df_m5 = self.connector.get_candles(
            symbol, "M5", self.config.strategy.bars_entry
        )
        df_h1 = self.connector.get_candles(
            symbol, "H1", self.config.strategy.bars_trend
        )

        # 4. Calculate indicators (for display)
        if not df_m5.empty and len(df_m5) > 30:
            from src.indicators import get_all_indicators

            df_m5_ind = get_all_indicators(df_m5)
            df_h1_ind = get_all_indicators(df_h1) if not df_h1.empty else df_h1

            last = df_m5_ind.iloc[-1]
            last_h1 = df_h1_ind.iloc[-1] if not df_h1_ind.empty else None

            self.state["indicators"] = {
                "ema8": float(last.get("ema8", 0)),
                "ema21": float(last.get("ema21", 0)),
                "ema50_h1": float(last_h1.get("ema50", 0)) if last_h1 is not None else 0.0,
                "rsi": float(last.get("rsi14", 0)),
                "macd_hist": float(last.get("macd_hist", 0)),
                "st_direction": int(last.get("st_direction", 0)),
                "supertrend": float(last.get("supertrend", 0)),
            }

        # 5. Get signal
        signal_info = self.strategy.analyze(df_m5, df_h1)
        self.state["signal"] = signal_info
        self.state["session_active"] = self.strategy.is_session_active()

        # 6. Account and trades
        account_info = self.connector.get_account_info()
        self.state["account"] = account_info

        open_trades = self.connector.get_open_trades()
        self.state["open_trades"] = open_trades

        trades_today = self.connector.get_trades_today()
        self.state["trades_today"] = trades_today

        daily_pnl = self.risk_manager.calculate_daily_pnl(trades_today)
        self.state["daily_pnl"] = daily_pnl

        # 7. Check risk limits before trading
        can_trade, reason = self.risk_manager.can_trade(
            account_info, trades_today, open_trades
        )

        # 8. Execute trade if signal and conditions allow
        signal = signal_info.get("signal", "NONE")
        confidence = signal_info.get("confidence", 0)
        atr = signal_info.get("atr", 0.0)

        if (
            signal != "NONE"
            and confidence >= 60
            and can_trade
            and spread_ok
            and atr > 0
        ):
            if self.mode == "paper":
                logger.info(
                    "[PAPER] Would execute %s | confidence=%d%% | spread=%.4f | atr=%.4f",
                    signal,
                    confidence,
                    price_info["spread"],
                    atr,
                )
                self._add_log(
                    f"[PAPER] {signal} signal | conf={confidence}% | {signal_info.get('reason', '')[:60]}"
                )
            else:
                self.execute_trade(signal, price_info, atr, account_info)
        else:
            if not can_trade:
                logger.debug("Cannot trade: %s", reason)
            elif not spread_ok:
                logger.debug("Spread too wide: %.4f", price_info["spread"])

        # 9. Manage trailing stops on open trades
        self.manage_open_trades(open_trades, price_info, atr)

        # 10. Log state
        logger.debug(
            "Tick | price=%.2f | spread=%.4f | signal=%s(%d%%) | open=%d | pnl=%.2f",
            price_info.get("ask", 0),
            price_info.get("spread", 0),
            signal,
            confidence,
            len(open_trades),
            daily_pnl,
        )
        self._add_log(
            f"{datetime.utcnow().strftime('%H:%M:%S')} | "
            f"Price={price_info.get('ask', 0):.2f} | "
            f"Signal={signal}({confidence}%) | "
            f"OpenTrades={len(open_trades)} | "
            f"DailyPnL=${daily_pnl:+.2f}"
        )

    # ------------------------------------------------------------------
    # Trade execution
    # ------------------------------------------------------------------

    def execute_trade(
        self,
        signal: str,
        price_info: Dict,
        atr: float,
        account_info: Dict,
    ) -> None:
        """Calculate size, levels, and place the order."""
        try:
            balance = account_info.get("balance", 0.0)
            risk_pct = self.config.risk.risk_per_trade

            # Entry price: ask for BUY, bid for SELL
            entry_price = price_info["ask"] if signal == "BUY" else price_info["bid"]

            # Position size
            units = self.strategy.calculate_position_size(
                balance=balance,
                atr=atr,
                risk_pct=risk_pct,
                min_lot=self.config.risk.min_lot,
                max_lot=self.config.risk.max_lot,
            )

            # Stop loss and take profit
            stop_loss, take_profit = self.risk_manager.get_trade_levels(
                current_price=entry_price,
                side=signal,
                atr=atr,
            )

            logger.info(
                "Executing %s | units=%.2f | entry=%.2f | sl=%.2f | tp=%.2f",
                signal,
                units,
                entry_price,
                stop_loss,
                take_profit,
            )

            trade_id = self.connector.place_order(
                symbol=self.config.symbol,
                side=signal,
                units=units,
                stop_loss=stop_loss,
                take_profit=take_profit,
            )

            if trade_id:
                trade_record = {
                    "id": trade_id,
                    "symbol": self.config.symbol,
                    "side": signal,
                    "units": units,
                    "entry_price": entry_price,
                    "stop_loss": stop_loss,
                    "take_profit": take_profit,
                    "atr": atr,
                    "open_time": datetime.now(timezone.utc).isoformat(),
                    "broker": self.broker,
                    "mode": self.mode,
                }
                self.save_trade(trade_record)
                self._add_log(
                    f"TRADE OPENED | {signal} | id={trade_id} | "
                    f"entry={entry_price:.2f} | sl={stop_loss:.2f} | tp={take_profit:.2f}"
                )
            else:
                logger.error("Order placement failed — no trade ID returned")
                self._add_log("ERROR: Order placement failed")

        except Exception as exc:
            logger.error("execute_trade error: %s", exc, exc_info=True)
            self._add_log(f"ERROR execute_trade: {exc}")

    # ------------------------------------------------------------------
    # Open trade management
    # ------------------------------------------------------------------

    def manage_open_trades(
        self,
        open_trades: List[Dict],
        price_info: Dict,
        atr: float,
    ) -> None:
        """Update trailing stops on all open trades."""
        if atr <= 0:
            return

        current_price = (price_info.get("bid", 0) + price_info.get("ask", 0)) / 2

        for trade in open_trades:
            try:
                new_sl = self.risk_manager.should_trail_stop(trade, current_price, atr)
                if new_sl is not None:
                    success = self.connector.modify_trade(
                        trade_id=trade["id"],
                        stop_loss=new_sl,
                    )
                    if success:
                        logger.info(
                            "Trailing stop updated | trade=%s | new_sl=%.5f",
                            trade["id"],
                            new_sl,
                        )
                        self._add_log(
                            f"Trail stop moved | trade={trade['id']} | sl={new_sl:.2f}"
                        )
            except Exception as exc:
                logger.error("manage_open_trades error (trade=%s): %s", trade.get("id"), exc)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save_trade(self, trade_info: Dict) -> None:
        """Append trade record to trades.json."""
        try:
            trades_file = self.config.trades_file
            os.makedirs(os.path.dirname(trades_file), exist_ok=True)

            existing: List[Dict] = []
            if os.path.exists(trades_file):
                with open(trades_file, "r", encoding="utf-8") as f:
                    try:
                        existing = json.load(f)
                    except json.JSONDecodeError:
                        existing = []

            existing.append(trade_info)

            with open(trades_file, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2, default=str)

            logger.debug("Trade saved to %s", trades_file)
        except Exception as exc:
            logger.error("save_trade error: %s", exc)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """Gracefully stop the bot."""
        logger.info("TradingBot stopping...")
        self.stop_event.set()

        if self.dashboard is not None:
            try:
                self.dashboard.stop()
            except Exception:
                pass

        try:
            self.connector.disconnect()
        except Exception:
            pass

        logger.info("TradingBot stopped")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _add_log(self, message: str) -> None:
        """Append a message to the in-memory log buffer (max 100 entries)."""
        self.state["logs"].append(message)
        if len(self.state["logs"]) > 100:
            self.state["logs"] = self.state["logs"][-100:]
