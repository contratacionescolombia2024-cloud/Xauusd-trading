"""OANDA connector for XAUUSD trading via oandapyV20."""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pandas as pd

logger = logging.getLogger("xauusd_bot")


class OANDAConnector:
    """Handles all communication with the OANDA REST API."""

    GRANULARITY_MAP = {
        "M1": "M1",
        "M5": "M5",
        "M15": "M15",
        "M30": "M30",
        "H1": "H1",
        "H4": "H4",
        "D": "D",
    }

    def __init__(self, account_id: str, access_token: str, environment: str = "practice"):
        self.account_id = account_id
        self.access_token = access_token
        self.environment = environment  # "practice" or "live"
        self._client = None
        self._connected = False

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self) -> bool:
        """Initialise the oandapyV20 API client."""
        try:
            import oandapyV20

            self._client = oandapyV20.API(
                access_token=self.access_token,
                environment=self.environment,
            )
            # Quick connectivity test
            self.get_account_info()
            self._connected = True
            logger.info(
                "OANDA connected | account=%s | env=%s",
                self.account_id,
                self.environment,
            )
            return True
        except Exception as exc:
            logger.error("OANDA connect failed: %s", exc)
            self._connected = False
            return False

    def disconnect(self) -> None:
        """No persistent connection to close; just reset state."""
        self._client = None
        self._connected = False
        logger.info("OANDA disconnected")

    def is_connected(self) -> bool:
        return self._connected and self._client is not None

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------

    def get_account_info(self) -> Dict:
        """Return balance, equity, margin, open positions count."""
        try:
            from oandapyV20.endpoints.accounts import AccountDetails

            req = AccountDetails(self.account_id)
            resp = self._client.request(req)
            acc = resp["account"]
            return {
                "balance": float(acc.get("balance", 0)),
                "equity": float(acc.get("NAV", acc.get("balance", 0))),
                "margin_used": float(acc.get("marginUsed", 0)),
                "margin_available": float(acc.get("marginAvailable", 0)),
                "open_trade_count": int(acc.get("openTradeCount", 0)),
                "unrealized_pl": float(acc.get("unrealizedPL", 0)),
            }
        except Exception as exc:
            logger.error("get_account_info error: %s", exc)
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
        self, symbol: str = "XAU_USD", granularity: str = "M5", count: int = 200
    ) -> pd.DataFrame:
        """Return OHLCV DataFrame with columns: time, open, high, low, close, volume."""
        try:
            from oandapyV20.endpoints.instruments import InstrumentsCandles

            params = {
                "count": str(count),
                "granularity": self.GRANULARITY_MAP.get(granularity, granularity),
                "price": "M",  # midpoint candles
            }
            req = InstrumentsCandles(symbol, params=params)
            resp = self._client.request(req)
            candles = resp.get("candles", [])

            rows = []
            for c in candles:
                if not c.get("complete", True):
                    continue
                mid = c["mid"]
                rows.append(
                    {
                        "time": pd.to_datetime(c["time"]),
                        "open": float(mid["o"]),
                        "high": float(mid["h"]),
                        "low": float(mid["l"]),
                        "close": float(mid["c"]),
                        "volume": int(c.get("volume", 0)),
                    }
                )

            df = pd.DataFrame(rows)
            if not df.empty:
                df.set_index("time", inplace=True)
                df.sort_index(inplace=True)
            return df
        except Exception as exc:
            logger.error("get_candles error (%s %s): %s", symbol, granularity, exc)
            return pd.DataFrame()

    def get_current_price(self, symbol: str = "XAU_USD") -> Dict:
        """Return {bid, ask, spread} for the instrument."""
        try:
            from oandapyV20.endpoints.pricing import PricingInfo

            params = {"instruments": symbol}
            req = PricingInfo(self.account_id, params=params)
            resp = self._client.request(req)
            price_data = resp["prices"][0]
            bid = float(price_data["bids"][0]["price"])
            ask = float(price_data["asks"][0]["price"])
            spread = round(ask - bid, 5)
            return {"bid": bid, "ask": ask, "spread": spread}
        except Exception as exc:
            logger.error("get_current_price error: %s", exc)
            return {"bid": 0.0, "ask": 0.0, "spread": 0.0}

    # ------------------------------------------------------------------
    # Order management
    # ------------------------------------------------------------------

    def place_order(
        self,
        symbol: str = "XAU_USD",
        side: str = "BUY",
        units: float = 100.0,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> Optional[str]:
        """Place a market order. Returns trade_id on success, None on failure.

        Args:
            side: 'BUY' or 'SELL'
            units: number of units (positive). OANDA uses negative for SELL.
        """
        try:
            from oandapyV20.endpoints.orders import OrderCreate

            signed_units = units if side == "BUY" else -units

            order_body: Dict = {
                "order": {
                    "type": "MARKET",
                    "instrument": symbol,
                    "units": str(int(signed_units)),
                    "timeInForce": "FOK",
                    "positionFill": "DEFAULT",
                }
            }

            if stop_loss is not None:
                order_body["order"]["stopLossOnFill"] = {
                    "price": f"{stop_loss:.5f}",
                    "timeInForce": "GTC",
                }
            if take_profit is not None:
                order_body["order"]["takeProfitOnFill"] = {
                    "price": f"{take_profit:.5f}",
                    "timeInForce": "GTC",
                }

            req = OrderCreate(self.account_id, data=order_body)
            resp = self._client.request(req)

            # Extract trade id from response
            trade_opened = resp.get("orderFillTransaction", {}).get("tradeOpened", {})
            trade_id = trade_opened.get("tradeID")
            logger.info(
                "Order placed | %s %s %s units | trade_id=%s", side, symbol, units, trade_id
            )
            return trade_id
        except Exception as exc:
            logger.error("place_order error: %s", exc)
            return None

    def close_position(self, trade_id: str) -> bool:
        """Close an open trade by its trade_id."""
        try:
            from oandapyV20.endpoints.trades import TradeClose

            req = TradeClose(self.account_id, trade_id)
            self._client.request(req)
            logger.info("Closed trade %s", trade_id)
            return True
        except Exception as exc:
            logger.error("close_position error (trade=%s): %s", trade_id, exc)
            return False

    def get_open_trades(self) -> List[Dict]:
        """Return list of open trades as dicts."""
        try:
            from oandapyV20.endpoints.trades import TradesList

            params = {"state": "OPEN"}
            req = TradesList(self.account_id, params=params)
            resp = self._client.request(req)
            trades = []
            for t in resp.get("trades", []):
                units = float(t.get("currentUnits", 0))
                side = "BUY" if units > 0 else "SELL"
                trades.append(
                    {
                        "id": t["id"],
                        "instrument": t.get("instrument", ""),
                        "side": side,
                        "units": abs(units),
                        "open_price": float(t.get("price", 0)),
                        "unrealized_pl": float(t.get("unrealizedPL", 0)),
                        "open_time": t.get("openTime", ""),
                        "stop_loss": float(
                            t.get("stopLossOrder", {}).get("price", 0) or 0
                        ),
                        "take_profit": float(
                            t.get("takeProfitOrder", {}).get("price", 0) or 0
                        ),
                    }
                )
            return trades
        except Exception as exc:
            logger.error("get_open_trades error: %s", exc)
            return []

    def modify_trade(
        self,
        trade_id: str,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> bool:
        """Modify SL and/or TP of an open trade."""
        try:
            from oandapyV20.endpoints.trades import TradeCRCDO

            data: Dict = {}
            if stop_loss is not None:
                data["stopLoss"] = {
                    "price": f"{stop_loss:.5f}",
                    "timeInForce": "GTC",
                }
            if take_profit is not None:
                data["takeProfit"] = {
                    "price": f"{take_profit:.5f}",
                    "timeInForce": "GTC",
                }

            if not data:
                return True  # nothing to modify

            req = TradeCRCDO(self.account_id, trade_id, data=data)
            self._client.request(req)
            logger.info("Modified trade %s | sl=%s tp=%s", trade_id, stop_loss, take_profit)
            return True
        except Exception as exc:
            logger.error("modify_trade error (trade=%s): %s", trade_id, exc)
            return False

    def get_trades_today(self) -> List[Dict]:
        """Return all trades (open + recently closed) opened today (UTC)."""
        try:
            from oandapyV20.endpoints.trades import TradesList

            today_start = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            params = {
                "state": "ALL",
                "count": "100",
            }
            req = TradesList(self.account_id, params=params)
            resp = self._client.request(req)
            trades_today = []
            for t in resp.get("trades", []):
                open_time_str = t.get("openTime", "")
                try:
                    open_time = pd.to_datetime(open_time_str, utc=True)
                    if open_time >= pd.Timestamp(today_start):
                        units = float(t.get("currentUnits", t.get("initialUnits", 0)))
                        side = "BUY" if units >= 0 else "SELL"
                        trades_today.append(
                            {
                                "id": t["id"],
                                "instrument": t.get("instrument", ""),
                                "side": side,
                                "units": abs(units),
                                "open_price": float(t.get("price", 0)),
                                "realized_pl": float(t.get("realizedPL", 0)),
                                "unrealized_pl": float(t.get("unrealizedPL", 0)),
                                "open_time": open_time_str,
                                "state": t.get("state", ""),
                            }
                        )
                except Exception:
                    pass
            return trades_today
        except Exception as exc:
            logger.error("get_trades_today error: %s", exc)
            return []
