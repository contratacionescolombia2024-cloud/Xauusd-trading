"""FastAPI web application for the XAUUSD Scalping Bot dashboard."""

import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

# ---------------------------------------------------------------------------
# Global shared state — the bot writes here; the API reads from here
# ---------------------------------------------------------------------------

BOT_STATE: Dict[str, Any] = {
    "running": False,
    "mode": "paper",
    "broker": "oanda",
    "connected": False,
    "account": {"balance": 0, "equity": 0, "pnl_today": 0},
    "signal": {"signal": "NONE", "confidence": 0, "reason": ""},
    "trades_open": [],
    "trades_history": [],
    "indicators": {},
    "last_update": "",
    "start_time": None,
    "errors": [],
    "logs": [],
}

# Reference to the running TradingBot instance (set by web_server / main)
bot_instance = None
_bot_thread: Optional[threading.Thread] = None

# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

app = FastAPI(title="XAUUSD Scalping Bot", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static files (index.html lives in static/)
_static_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")

# ---------------------------------------------------------------------------
# WebSocket connection manager
# ---------------------------------------------------------------------------


class ConnectionManager:
    def __init__(self) -> None:
        self.active: List[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: Dict) -> None:
        dead: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()

# ---------------------------------------------------------------------------
# Background task: push state to all WebSocket clients every 2 seconds
# ---------------------------------------------------------------------------


async def _ws_broadcaster() -> None:
    while True:
        await asyncio.sleep(2)
        if not manager.active:
            continue
        payload = _build_ws_payload()
        await manager.broadcast(payload)


@app.on_event("startup")
async def startup_event() -> None:
    asyncio.create_task(_ws_broadcaster())


# ---------------------------------------------------------------------------
# Helper builders
# ---------------------------------------------------------------------------


def _uptime() -> str:
    start = BOT_STATE.get("start_time")
    if not start:
        return "N/A"
    try:
        delta = datetime.now(timezone.utc) - datetime.fromisoformat(start)
        total = int(delta.total_seconds())
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return "N/A"


def _sync_from_bot() -> None:
    """Copy live data from bot_instance into BOT_STATE."""
    global bot_instance
    if bot_instance is None:
        return
    state = getattr(bot_instance, "state", {})
    BOT_STATE["connected"] = state.get("connected", False)
    BOT_STATE["mode"] = state.get("mode", BOT_STATE["mode"])
    BOT_STATE["broker"] = state.get("broker", BOT_STATE["broker"])
    BOT_STATE["indicators"] = state.get("indicators", {})
    BOT_STATE["signal"] = state.get("signal", BOT_STATE["signal"])
    BOT_STATE["logs"] = state.get("logs", [])

    # account
    acct = state.get("account", {})
    BOT_STATE["account"] = {
        "balance": acct.get("balance", 0),
        "equity": acct.get("equity", acct.get("balance", 0)),
        "pnl_today": state.get("daily_pnl", 0),
    }

    # trades
    open_trades = state.get("open_trades", [])
    BOT_STATE["trades_open"] = open_trades

    trades_today = state.get("trades_today", [])
    BOT_STATE["trades_history"] = trades_today

    BOT_STATE["last_update"] = datetime.now(timezone.utc).isoformat()


def _build_ws_payload() -> Dict:
    _sync_from_bot()
    acct = BOT_STATE["account"]
    bal = acct.get("balance", 0)
    pnl = acct.get("pnl_today", 0)
    pnl_pct = (pnl / bal * 100) if bal else 0.0
    return {
        "account": {
            **acct,
            "pnl_pct": round(pnl_pct, 2),
        },
        "signal": BOT_STATE["signal"],
        "trades_open": BOT_STATE["trades_open"],
        "trades_history": BOT_STATE["trades_history"],
        "indicators": BOT_STATE["indicators"],
        "bot_running": BOT_STATE["running"],
        "mode": BOT_STATE["mode"],
        "broker": BOT_STATE["broker"],
        "connected": BOT_STATE["connected"],
        "uptime": _uptime(),
        "logs": BOT_STATE["logs"][-20:],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def root() -> FileResponse:
    index = os.path.join(_static_dir, "index.html")
    if os.path.exists(index):
        return FileResponse(index)
    return HTMLResponse("<h1>XAUUSD Bot — index.html not found</h1>", status_code=404)


@app.get("/api/status")
async def get_status() -> Dict:
    _sync_from_bot()
    return {
        "running": BOT_STATE["running"],
        "mode": BOT_STATE["mode"],
        "broker": BOT_STATE["broker"],
        "connected": BOT_STATE["connected"],
        "uptime": _uptime(),
    }


@app.get("/api/account")
async def get_account() -> Dict:
    _sync_from_bot()
    acct = BOT_STATE["account"]
    bal = acct.get("balance", 0)
    pnl = acct.get("pnl_today", 0)
    pnl_pct = (pnl / bal * 100) if bal else 0.0
    return {
        "balance": acct.get("balance", 0),
        "equity": acct.get("equity", 0),
        "pnl_today": pnl,
        "pnl_pct": round(pnl_pct, 2),
    }


@app.get("/api/signal")
async def get_signal() -> Dict:
    _sync_from_bot()
    sig = BOT_STATE["signal"]
    return {
        "signal": sig.get("signal", "NONE"),
        "confidence": sig.get("confidence", 0),
        "reason": sig.get("reason", ""),
        "timestamp": BOT_STATE.get("last_update", ""),
    }


@app.get("/api/trades/open")
async def get_open_trades() -> List:
    _sync_from_bot()
    return BOT_STATE["trades_open"]


@app.get("/api/trades/history")
async def get_trades_history() -> List:
    _sync_from_bot()
    return BOT_STATE["trades_history"]


@app.get("/api/indicators")
async def get_indicators() -> Dict:
    _sync_from_bot()
    return BOT_STATE["indicators"]


@app.post("/api/bot/start")
async def start_bot(body: Dict) -> Dict:
    global bot_instance, _bot_thread

    if BOT_STATE["running"]:
        return {"ok": False, "message": "Bot is already running"}

    mode = body.get("mode", "paper")
    broker = body.get("broker", "oanda")

    BOT_STATE["mode"] = mode
    BOT_STATE["broker"] = broker
    BOT_STATE["running"] = True
    BOT_STATE["start_time"] = datetime.now(timezone.utc).isoformat()
    BOT_STATE["errors"] = []
    BOT_STATE["logs"] = []

    def _run_bot() -> None:
        global bot_instance
        try:
            from src.bot import TradingBot

            bot_instance = TradingBot(mode=mode, broker=broker)
            bot_instance.run()
        except Exception as exc:
            BOT_STATE["errors"].append(str(exc))
        finally:
            BOT_STATE["running"] = False
            BOT_STATE["connected"] = False
            bot_instance = None

    _bot_thread = threading.Thread(target=_run_bot, daemon=True, name="bot-thread")
    _bot_thread.start()

    return {"ok": True, "message": f"Bot started in {mode} mode using {broker}"}


@app.post("/api/bot/stop")
async def stop_bot() -> Dict:
    global bot_instance

    if not BOT_STATE["running"]:
        return {"ok": False, "message": "Bot is not running"}

    if bot_instance is not None:
        try:
            bot_instance.stop()
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    BOT_STATE["running"] = False
    BOT_STATE["connected"] = False
    bot_instance = None

    return {"ok": True, "message": "Bot stopped"}


@app.delete("/api/trades/{trade_id}")
async def close_trade(trade_id: str) -> Dict:
    global bot_instance
    if bot_instance is None:
        return {"ok": False, "message": "Bot not running"}
    try:
        connector = getattr(bot_instance, "connector", None)
        if connector:
            connector.close_trade(trade_id)
        return {"ok": True, "message": f"Trade {trade_id} closed"}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await manager.connect(websocket)
    try:
        # Send initial state immediately on connect
        await websocket.send_json(_build_ws_payload())
        while True:
            # Keep the connection alive by listening for messages (ping/pong)
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=30)
            except asyncio.TimeoutError:
                pass  # No client message — that is fine
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)
