"""MetaTrader 5 connector for XAUUSD trading."""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pandas as pd

logger = logging.getLogger("xauusd_bot")


class MT5Connector:
    """Handles all communication with a MetaTrader 5 terminal."""

    TF_MAP = {
        "M1": 1,
        "M5": 5,
        "M15": 15,
        "M30": 30,
        "H1": 16385,
        "H4": 16388,
        "D": 16408,
    }

    def __init__(
        self,
        login: int,
        password: str,
        server: str,
        path: str = "",
    ):
        self.login = login
        self.password = password
        self.server = server
        self.path = path
        self._mt5 = None
        self._connected = False

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self) -> bool:
        """Initialise and login to the MT5 terminal."""
        try:
            import MetaTrader5 as mt5

            self._mt5 = mt5

            init_kwargs: Dict = {}
            if self.path:
                init_kwargs["path"] = self.path

            if not mt5.initialize(**init_kwargs):
                logger.error("MT5 initialize failed: %s", mt5.last_error())
                return False

            if not mt5.login(self.login, password=self.password, server=self.server):
                logger.error("MT5 login failed: %s", mt5.last_error())
                mt5.shutdown()
                return False

            self._connected = True
            info = mt5.account_info()
            logger.info(
                "MT5 connected | login=%s | server=%s | balance=%.2f",
                self.login,
                self.server,
                info.balance if info else 0,
            )
            return True
        except ImportError:
            logger.error("MetaTrader5 package not available on this platform")
            return False
        except Exception as exc:
            logger.error("MT5 connect error: %s", exc)
            return False

    def disconnect(self) -> None:
        """Shutdown the MT5 connection."""
        if self._mt5 is not None:
            try:
                self._mt5.shutdown()
            except Exception:
                pass
        self._mt5 = None
        self._connected = False
        logger.info("MT5 disconnected")

    def is_connected(self) -> bool:
        return self._connected and self._mt5 is not None

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------

    def get_account_info(self) -> Dict:
        """Return balance, equity, margin info."""
        try:
            info = self._mt5.account_info()
            if info is None:
                raise RuntimeError("account_info returned None")
            return {
                "balance": float(info.balance),
                "equity": float(info.equity),
                "margin_used": float(info.margin),
                "margin_available": float(info.margin_free),
                "open_trade_count": len(self._mt5.positions_get() or []),
                "unrealized_pl": float(info.profit),
            }
        except Exception as exc:
            logger.error("MT5 get_account_info error: %s", exc)
            return {
                "balance": 0.0,
                "equity": 0.0,
                "margin_used": 0.0,
                "margin_available": 0.0,
                "open_trade_count": 0,
                "unrealized_pl": 0.0,
            }

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------

    def get_candles(
        self, symbol: str = "XAUUSD", granularity: str = "M5", count: int = 200
    ) -> pd.DataFrame:
        """Return OHLCV DataFrame."""
        try:
            tf = self._resolve_timeframe(granularity)
            rates = self._mt5.copy_rates_from_pos(symbol, tf, 0, count)
            if rates is None or len(rates) == 0:
                logger.warning("MT5 get_candles returned empty for %s %s", symbol, granularity)
                return pd.DataFrame()

            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
            df = df.rename(
                columns={
                    "tick_volume": "volume",
                    "open": "open",
                    "high": "high",
                    "low": "low",
                    "close": "close",
                }
            )
            df = df[["time", "open", "high", "low", "close", "volume"]].copy()
            df.set_index("time", inplace=True)
            df.sort_index(inplace=True)
            return df
        except Exception as exc:
            logger.error("MT5 get_candles error (%s %s): %s", symbol, granularity, exc)
            return pd.DataFrame()

    def get_current_price(self, symbol: str = "XAUUSD") -> Dict:
        """Return {bid, ask, spread}."""
        try:
            tick = self._mt5.symbol_info_tick(symbol)
            if tick is None:
                raise RuntimeError("symbol_info_tick returned None")
            bid = float(tick.bid)
            ask = float(tick.ask)
            spread = round(ask - bid, 5)
            return {"bid": bid, "ask": ask, "spread": spread}
        except Exception as exc:
            logger.error("MT5 get_current_price error: %s", exc)
            return {"bid": 0.0, "ask": 0.0, "spread": 0.0}

    # ------------------------------------------------------------------
    # Order management
    # ------------------------------------------------------------------

    def place_order(
        self,
        symbol: str = "XAUUSD",
        side: str = "BUY",
        units: float = 0.01,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> Optional[str]:
        """Place a market order. units here = lots for MT5.
        Returns ticket (str) on success, None on failure.
        """
        try:
            order_type = self._mt5.ORDER_TYPE_BUY if side == "BUY" else self._mt5.ORDER_TYPE_SELL
            tick = self._mt5.symbol_info_tick(symbol)
            price = tick.ask if side == "BUY" else tick.bid

            request: Dict = {
                "action": self._mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": float(units),
                "type": order_type,
                "price": price,
                "deviation": 20,
                "magic": 234000,
                "comment": "xauusd_bot",
                "type_time": self._mt5.ORDER_TIME_GTC,
                "type_filling": self._mt5.ORDER_FILLING_IOC,
            }

            if stop_loss is not None:
                request["sl"] = float(stop_loss)
            if take_profit is not None:
                request["tp"] = float(take_profit)

            result = self._mt5.order_send(request)
            if result is None or result.retcode != self._mt5.TRADE_RETCODE_DONE:
                retcode = result.retcode if result else "None"
                logger.error("MT5 place_order failed: retcode=%s", retcode)
                return None

            ticket = str(result.order)
            logger.info(
                "MT5 order placed | %s %s %.2f lots | ticket=%s",
                side, symbol, units, ticket,
            )
            return ticket
        except Exception as exc:
            logger.error("MT5 place_order error: %s", exc)
            return None

    def close_position(self, trade_id: str) -> bool:
        """Close an open position by ticket."""
        try:
            ticket = int(trade_id)
            position = None
            for pos in (self._mt5.positions_get() or []):
                if pos.ticket == ticket:
                    position = pos
                    break

            if position is None:
                logger.warning("MT5 close_position: ticket %s not found", trade_id)
                return False

            symbol = position.symbol
            volume = position.volume
            if position.type == self._mt5.POSITION_TYPE_BUY:
                order_type = self._mt5.ORDER_TYPE_SELL
                price = self._mt5.symbol_info_tick(symbol).bid
            else:
                order_type = self._mt5.ORDER_TYPE_BUY
                price = self._mt5.symbol_info_tick(symbol).ask

            request = {
                "action": self._mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": volume,
                "type": order_type,
                "position": ticket,
                "price": price,
                "deviation": 20,
                "magic": 234000,
                "comment": "xauusd_bot_close",
                "type_time": self._mt5.ORDER_TIME_GTC,
                "type_filling": self._mt5.ORDER_FILLING_IOC,
            }

            result = self._mt5.order_send(request)
            if result is None or result.retcode != self._mt5.TRADE_RETCODE_DONE:
                retcode = result.retcode if result else "None"
                logger.error("MT5 close_position failed: retcode=%s", retcode)
                return False

            logger.info("MT5 closed position ticket=%s", trade_id)
            return True
        except Exception as exc:
            logger.error("MT5 close_position error (ticket=%s): %s", trade_id, exc)
            return False

    def get_open_trades(self) -> List[Dict]:
        """Return list of open positions."""
        try:
            positions = self._mt5.positions_get() or []
            trades = []
            for pos in positions:
                side = "BUY" if pos.type == self._mt5.POSITION_TYPE_BUY else "SELL"
                trades.append(
                    {
                        "id": str(pos.ticket),
                        "instrument": pos.symbol,
                        "side": side,
                        "units": float(pos.volume),
                        "open_price": float(pos.price_open),
                        "unrealized_pl": float(pos.profit),
                        "open_time": datetime.fromtimestamp(
                            pos.time, tz=timezone.utc
                        ).isoformat(),
                        "stop_loss": float(pos.sl),
                        "take_profit": float(pos.tp),
                    }
                )
            return trades
        except Exception as exc:
            logger.error("MT5 get_open_trades error: %s", exc)
            return []

    def modify_trade(
        self,
        trade_id: str,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> bool:
        """Modify SL/TP of an open position."""
        try:
            ticket = int(trade_id)
            position = None
            for pos in (self._mt5.positions_get() or []):
                if pos.ticket == ticket:
                    position = pos
                    break

            if position is None:
                logger.warning("MT5 modify_trade: ticket %s not found", trade_id)
                return False

            request = {
                "action": self._mt5.TRADE_ACTION_SLTP,
                "symbol": position.symbol,
                "position": ticket,
                "sl": float(stop_loss) if stop_loss is not None else float(position.sl),
                "tp": float(take_profit) if take_profit is not None else float(position.tp),
            }

            result = self._mt5.order_send(request)
            if result is None or result.retcode != self._mt5.TRADE_RETCODE_DONE:
                retcode = result.retcode if result else "None"
                logger.error("MT5 modify_trade failed: retcode=%s", retcode)
                return False

            logger.info(
                "MT5 modified trade %s | sl=%s tp=%s", trade_id, stop_loss, take_profit
            )
            return True
        except Exception as exc:
            logger.error("MT5 modify_trade error (ticket=%s): %s", trade_id, exc)
            return False

    def get_trades_today(self) -> List[Dict]:
        """Return all deals executed today."""
        try:
            today = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            now = datetime.now(timezone.utc)
            deals = self._mt5.history_deals_get(today, now) or []
            trades = []
            for deal in deals:
                if deal.entry == self._mt5.DEAL_ENTRY_IN:
                    side = "BUY" if deal.type == self._mt5.DEAL_TYPE_BUY else "SELL"
                    trades.append(
                        {
                            "id": str(deal.ticket),
                            "instrument": deal.symbol,
                            "side": side,
                            "units": float(deal.volume),
                            "open_price": float(deal.price),
                            "realized_pl": float(deal.profit),
                            "unrealized_pl": 0.0,
                            "open_time": datetime.fromtimestamp(
                                deal.time, tz=timezone.utc
                            ).isoformat(),
                            "state": "CLOSED",
                        }
                    )
            return trades
        except Exception as exc:
            logger.error("MT5 get_trades_today error: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_timeframe(self, granularity: str) -> int:
        """Map string granularity to MT5 timeframe constant."""
        if self._mt5 is None:
            return self.TF_MAP.get(granularity, 5)

        tf_const_map = {
            "M1": self._mt5.TIMEFRAME_M1,
            "M5": self._mt5.TIMEFRAME_M5,
            "M15": self._mt5.TIMEFRAME_M15,
            "M30": self._mt5.TIMEFRAME_M30,
            "H1": self._mt5.TIMEFRAME_H1,
            "H4": self._mt5.TIMEFRAME_H4,
            "D": self._mt5.TIMEFRAME_D1,
        }
        return tf_const_map.get(granularity, self._mt5.TIMEFRAME_M5)
