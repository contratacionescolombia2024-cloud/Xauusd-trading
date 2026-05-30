"""Terminal dashboard using Rich for XAUUSD scalping bot."""

import logging
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger("xauusd_bot")

try:
    from rich.console import Console
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich.columns import Columns
    from rich import box

    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False
    logger.warning("rich not installed — dashboard disabled")


def _signal_color(signal: str) -> str:
    """Map signal string to rich color name."""
    return {"BUY": "green", "SELL": "red", "NONE": "yellow"}.get(signal.upper(), "white")


def _pnl_color(value: float) -> str:
    return "green" if value >= 0 else "red"


# ---------------------------------------------------------------------------
# Panel builders
# ---------------------------------------------------------------------------


def _build_account_panel(state: Dict) -> Panel:
    account = state.get("account", {})
    balance = account.get("balance", 0.0)
    equity = account.get("equity", 0.0)
    margin_used = account.get("margin_used", 0.0)
    unrealized_pl = account.get("unrealized_pl", 0.0)
    daily_pnl = state.get("daily_pnl", 0.0)

    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", min_width=18)
    grid.add_column(justify="right")

    grid.add_row("Balance:", f"[white]${balance:,.2f}[/white]")
    grid.add_row("Equity:", f"[white]${equity:,.2f}[/white]")
    grid.add_row("Margin Used:", f"[white]${margin_used:,.2f}[/white]")
    grid.add_row(
        "Unrealized P&L:",
        f"[{_pnl_color(unrealized_pl)}]${unrealized_pl:+.2f}[/{_pnl_color(unrealized_pl)}]",
    )
    grid.add_row(
        "Daily P&L:",
        f"[{_pnl_color(daily_pnl)}]${daily_pnl:+.2f}[/{_pnl_color(daily_pnl)}]",
    )

    return Panel(grid, title="[bold]Account[/bold]", border_style="blue")


def _build_signal_panel(state: Dict) -> Panel:
    signal_info = state.get("signal", {})
    signal = signal_info.get("signal", "NONE")
    confidence = signal_info.get("confidence", 0)
    reason = signal_info.get("reason", "—")
    atr = signal_info.get("atr", 0.0)

    color = _signal_color(signal)

    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", min_width=14)
    grid.add_column()

    grid.add_row("Signal:", f"[bold {color}]{signal}[/bold {color}]")
    grid.add_row("Confidence:", f"[white]{confidence}%[/white]")
    grid.add_row("ATR:", f"[white]{atr:.4f}[/white]")
    grid.add_row("Reason:", f"[dim]{reason[:80]}[/dim]")

    session_active = state.get("session_active", False)
    session_str = "[green]ACTIVE[/green]" if session_active else "[red]CLOSED[/red]"
    grid.add_row("Session:", session_str)

    return Panel(grid, title="[bold]Current Signal[/bold]", border_style="magenta")


def _build_indicators_panel(state: Dict) -> Panel:
    indicators = state.get("indicators", {})

    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", min_width=14)
    grid.add_column(justify="right")

    grid.add_row("EMA 8:", f"[white]{indicators.get('ema8', 0):.2f}[/white]")
    grid.add_row("EMA 21:", f"[white]{indicators.get('ema21', 0):.2f}[/white]")
    grid.add_row("EMA 50 (H1):", f"[white]{indicators.get('ema50_h1', 0):.2f}[/white]")
    grid.add_row("RSI 14:", f"[white]{indicators.get('rsi', 0):.1f}[/white]")
    grid.add_row("MACD Hist:", f"[white]{indicators.get('macd_hist', 0):.4f}[/white]")

    st_dir = indicators.get("st_direction", 0)
    st_color = "green" if st_dir == 1 else ("red" if st_dir == -1 else "white")
    st_label = "UP" if st_dir == 1 else ("DOWN" if st_dir == -1 else "—")
    grid.add_row("SuperTrend:", f"[{st_color}]{st_label}[/{st_color}]")

    return Panel(grid, title="[bold]Indicators (M5)[/bold]", border_style="cyan")


def _build_open_trades_panel(state: Dict) -> Panel:
    open_trades: List[Dict] = state.get("open_trades", [])

    table = Table(
        box=box.SIMPLE,
        show_header=True,
        header_style="bold white",
        expand=True,
    )
    table.add_column("ID", style="dim", width=8)
    table.add_column("Side", width=6)
    table.add_column("Entry", justify="right", width=10)
    table.add_column("SL", justify="right", width=10)
    table.add_column("TP", justify="right", width=10)
    table.add_column("P&L", justify="right", width=10)

    if not open_trades:
        table.add_row("—", "—", "—", "—", "—", "—")
    else:
        for t in open_trades:
            side = t.get("side", "")
            side_color = "green" if side == "BUY" else "red"
            pl = float(t.get("unrealized_pl", 0))
            pl_color = _pnl_color(pl)
            table.add_row(
                str(t.get("id", ""))[:8],
                f"[{side_color}]{side}[/{side_color}]",
                f"{float(t.get('open_price', 0)):.2f}",
                f"{float(t.get('stop_loss', 0)):.2f}",
                f"{float(t.get('take_profit', 0)):.2f}",
                f"[{pl_color}]{pl:+.2f}[/{pl_color}]",
            )

    return Panel(table, title="[bold]Open Trades[/bold]", border_style="yellow")


def _build_recent_trades_panel(state: Dict) -> Panel:
    trades_today: List[Dict] = state.get("trades_today", [])

    table = Table(
        box=box.SIMPLE,
        show_header=True,
        header_style="bold white",
        expand=True,
    )
    table.add_column("ID", style="dim", width=8)
    table.add_column("Side", width=6)
    table.add_column("Entry", justify="right", width=10)
    table.add_column("P&L", justify="right", width=10)
    table.add_column("State", width=8)

    recent = trades_today[-10:] if len(trades_today) > 10 else trades_today

    if not recent:
        table.add_row("—", "—", "—", "—", "—")
    else:
        for t in recent:
            side = t.get("side", "")
            side_color = "green" if side == "BUY" else "red"
            pl = float(t.get("realized_pl", 0)) + float(t.get("unrealized_pl", 0))
            pl_color = _pnl_color(pl)
            table.add_row(
                str(t.get("id", ""))[:8],
                f"[{side_color}]{side}[/{side_color}]",
                f"{float(t.get('open_price', 0)):.2f}",
                f"[{pl_color}]{pl:+.2f}[/{pl_color}]",
                t.get("state", "")[:8],
            )

    return Panel(table, title="[bold]Today's Trades[/bold]", border_style="green")


def _build_logs_panel(state: Dict) -> Panel:
    logs: List[str] = state.get("logs", [])
    last_10 = logs[-10:] if len(logs) > 10 else logs
    text = "\n".join(last_10) if last_10 else "[dim]No logs yet[/dim]"
    return Panel(text, title="[bold]Recent Logs[/bold]", border_style="white")


def _build_header(state: Dict) -> Panel:
    broker = state.get("broker", "OANDA").upper()
    mode = state.get("mode", "paper").upper()
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    connected = state.get("connected", False)
    conn_str = "[green]CONNECTED[/green]" if connected else "[red]DISCONNECTED[/red]"

    title_text = (
        f"[bold yellow]XAUUSD Scalping Bot[/bold yellow]  |  "
        f"Broker: [cyan]{broker}[/cyan]  |  "
        f"Mode: [magenta]{mode}[/magenta]  |  "
        f"{conn_str}  |  "
        f"[dim]{now}[/dim]"
    )
    return Panel(title_text, border_style="yellow")


# ---------------------------------------------------------------------------
# Public factory function
# ---------------------------------------------------------------------------


def create_dashboard(bot_state: Dict):
    """Build a Rich renderable layout from bot_state dict.

    Can be used standalone (Console.print) or inside a Live context.
    """
    if not RICH_AVAILABLE:
        return None

    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="main"),
        Layout(name="logs", size=14),
    )
    layout["main"].split_row(
        Layout(name="left"),
        Layout(name="right"),
    )
    layout["left"].split_column(
        Layout(name="account", size=10),
        Layout(name="signal", size=9),
        Layout(name="indicators"),
    )
    layout["right"].split_column(
        Layout(name="open_trades"),
        Layout(name="recent_trades"),
    )

    layout["header"].update(_build_header(bot_state))
    layout["account"].update(_build_account_panel(bot_state))
    layout["signal"].update(_build_signal_panel(bot_state))
    layout["indicators"].update(_build_indicators_panel(bot_state))
    layout["open_trades"].update(_build_open_trades_panel(bot_state))
    layout["recent_trades"].update(_build_recent_trades_panel(bot_state))
    layout["logs"].update(_build_logs_panel(bot_state))

    return layout


# ---------------------------------------------------------------------------
# Dashboard class
# ---------------------------------------------------------------------------


class Dashboard:
    """Manages a Rich Live display for the trading bot.

    Usage:
        dashboard = Dashboard()
        dashboard.start()
        ...
        dashboard.update(state)
        ...
        dashboard.stop()
    """

    def __init__(self):
        if not RICH_AVAILABLE:
            logger.warning("Rich not available — dashboard disabled")
            self._live = None
            return

        self._console = Console()
        self._live = Live(
            renderable=Panel("[dim]Initialising...[/dim]"),
            console=self._console,
            refresh_per_second=1,
            screen=True,
        )

    def start(self) -> None:
        """Start the Live display."""
        if self._live is not None:
            try:
                self._live.start()
                logger.info("Dashboard started")
            except Exception as exc:
                logger.error("Dashboard start error: %s", exc)

    def update(self, state: Dict) -> None:
        """Refresh the display with new bot state."""
        if self._live is None:
            return
        try:
            renderable = create_dashboard(state)
            if renderable is not None:
                self._live.update(renderable)
        except Exception as exc:
            logger.error("Dashboard update error: %s", exc)

    def stop(self) -> None:
        """Stop the Live display."""
        if self._live is not None:
            try:
                self._live.stop()
                logger.info("Dashboard stopped")
            except Exception as exc:
                logger.error("Dashboard stop error: %s", exc)
