#!/usr/bin/env python3
"""Simple backtester for the XAUUSD scalping strategy using yfinance data."""

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from src.config import BotConfig, StrategyConfig, RiskConfig
from src.indicators import get_all_indicators
from src.strategy import ScalpingStrategy
from src.risk_manager import RiskManager
from src.logger import setup_logger

logger = logging.getLogger("xauusd_bot")

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich import box

    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False


class Backtester:
    """Backtests the scalping strategy on historical XAUUSD data.

    Workflow:
    1. Download 1-year of 5m XAUUSD data via yfinance
    2. Calculate indicators and apply strategy bar-by-bar
    3. Simulate fills with spread + slippage
    4. Compute performance metrics
    5. Display results with Rich table and save to JSON
    """

    SPREAD = 0.30        # simulated spread in price units
    SLIPPAGE = 0.10      # simulated slippage per entry/exit
    INITIAL_BALANCE = 10_000.0
    RESULTS_FILE = "backtest_results.json"

    def __init__(self):
        os.makedirs("logs", exist_ok=True)
        setup_logger("xauusd_bot", log_file="logs/backtest.log")

        self.config = BotConfig()
        self.strategy = ScalpingStrategy(self.config.strategy)
        self.risk_manager = RiskManager(self.config.risk)

    # ------------------------------------------------------------------
    # Data download
    # ------------------------------------------------------------------

    def download_data(self) -> pd.DataFrame:
        """Download 1 year of 5-minute XAUUSD data from Yahoo Finance."""
        logger.info("Downloading XAUUSD 5m data from yfinance (1 year)...")
        try:
            import yfinance as yf

            end = datetime.utcnow()
            start = end - timedelta(days=59)  # yfinance 5m limit is ~60 days

            ticker = yf.Ticker("GC=F")  # Gold futures
            df = ticker.history(start=start, end=end, interval="5m")

            if df.empty:
                logger.error("yfinance returned empty data")
                return pd.DataFrame()

            df = df.rename(
                columns={
                    "Open": "open",
                    "High": "high",
                    "Low": "low",
                    "Close": "close",
                    "Volume": "volume",
                }
            )
            df.index = pd.to_datetime(df.index, utc=True)
            df = df[["open", "high", "low", "close", "volume"]].dropna()
            df.sort_index(inplace=True)
            logger.info("Downloaded %d bars", len(df))
            return df

        except Exception as exc:
            logger.error("download_data error: %s", exc)
            return pd.DataFrame()

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def run(self) -> Dict:
        """Execute full backtest and return results dict."""
        df = self.download_data()
        if df.empty:
            logger.error("No data — aborting backtest")
            return {}

        # Calculate H1 data by resampling
        df_h1 = (
            df.resample("1h")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
            .dropna()
        )

        # Pre-calculate indicators on full data
        df = get_all_indicators(df)
        df_h1 = get_all_indicators(df_h1)

        logger.info("Running backtest on %d M5 bars...", len(df))

        balance = self.INITIAL_BALANCE
        equity = balance
        trades: List[Dict] = []
        open_trade: Optional[Dict] = None

        # Warm-up period: skip first 60 bars for indicator stabilisation
        start_idx = 60
        peak_equity = balance
        max_drawdown = 0.0

        for i in range(start_idx, len(df)):
            bar = df.iloc[i]
            bar_time = df.index[i]

            # Get H1 context up to current bar
            h1_slice = df_h1[df_h1.index <= bar_time].tail(100)

            # Build synthetic candle window for strategy
            m5_window = df.iloc[max(0, i - 199): i + 1].copy()

            # Skip if not in session
            hour_utc = bar_time.hour
            in_session = (
                self.config.strategy.london_open <= hour_utc < self.config.strategy.london_close
                or self.config.strategy.ny_open <= hour_utc < self.config.strategy.ny_close
            )

            # --- Manage open trade ---
            if open_trade is not None:
                current_price = float(bar["close"])
                sl = open_trade["stop_loss"]
                tp = open_trade["take_profit"]
                side = open_trade["side"]
                atr = open_trade["atr"]

                exited = False
                exit_price = None
                exit_reason = ""

                if side == "BUY":
                    if float(bar["low"]) <= sl:
                        exit_price = sl - self.SLIPPAGE
                        exit_reason = "SL"
                        exited = True
                    elif float(bar["high"]) >= tp:
                        exit_price = tp - self.SLIPPAGE
                        exit_reason = "TP"
                        exited = True
                else:  # SELL
                    if float(bar["high"]) >= sl:
                        exit_price = sl + self.SLIPPAGE
                        exit_reason = "SL"
                        exited = True
                    elif float(bar["low"]) <= tp:
                        exit_price = tp + self.SLIPPAGE
                        exit_reason = "TP"
                        exited = True

                if exited and exit_price is not None:
                    units = open_trade["units"]
                    if side == "BUY":
                        pnl = (exit_price - open_trade["entry_price"]) * units * 100
                    else:
                        pnl = (open_trade["entry_price"] - exit_price) * units * 100

                    balance += pnl
                    equity = balance
                    open_trade["exit_price"] = exit_price
                    open_trade["exit_time"] = bar_time.isoformat()
                    open_trade["pnl"] = round(pnl, 2)
                    open_trade["exit_reason"] = exit_reason
                    open_trade["state"] = "CLOSED"
                    trades.append(open_trade)
                    open_trade = None

                    peak_equity = max(peak_equity, equity)
                    drawdown = (peak_equity - equity) / peak_equity * 100
                    max_drawdown = max(max_drawdown, drawdown)

            # --- Check for new signal (only if no open trade) ---
            if open_trade is None and in_session and len(m5_window) >= 50:
                signal_info = self.strategy.analyze(m5_window, h1_slice)
                signal = signal_info.get("signal", "NONE")
                confidence = signal_info.get("confidence", 0)
                atr = signal_info.get("atr", 0.0)

                if signal != "NONE" and confidence >= 60 and atr > 0:
                    # Simulate spread on entry
                    if signal == "BUY":
                        entry_price = float(bar["close"]) + self.SPREAD / 2 + self.SLIPPAGE
                    else:
                        entry_price = float(bar["close"]) - self.SPREAD / 2 - self.SLIPPAGE

                    units = self.strategy.calculate_position_size(
                        balance=balance,
                        atr=atr,
                        risk_pct=self.config.risk.risk_per_trade,
                        min_lot=self.config.risk.min_lot,
                        max_lot=self.config.risk.max_lot,
                    )

                    sl, tp = self.risk_manager.get_trade_levels(
                        current_price=entry_price,
                        side=signal,
                        atr=atr,
                    )

                    open_trade = {
                        "side": signal,
                        "entry_price": entry_price,
                        "stop_loss": sl,
                        "take_profit": tp,
                        "units": units,
                        "atr": atr,
                        "entry_time": bar_time.isoformat(),
                        "state": "OPEN",
                        "confidence": confidence,
                    }

        # Close any remaining open trade at last bar
        if open_trade is not None:
            last_bar = df.iloc[-1]
            exit_price = float(last_bar["close"])
            units = open_trade["units"]
            side = open_trade["side"]
            if side == "BUY":
                pnl = (exit_price - open_trade["entry_price"]) * units * 100
            else:
                pnl = (open_trade["entry_price"] - exit_price) * units * 100
            balance += pnl
            open_trade["exit_price"] = exit_price
            open_trade["exit_time"] = df.index[-1].isoformat()
            open_trade["pnl"] = round(pnl, 2)
            open_trade["exit_reason"] = "END"
            open_trade["state"] = "CLOSED"
            trades.append(open_trade)

        # ------------------------------------------------------------------
        # Metrics
        # ------------------------------------------------------------------
        results = self._calculate_metrics(trades, balance)
        results["initial_balance"] = self.INITIAL_BALANCE
        results["final_balance"] = round(balance, 2)
        results["max_drawdown_pct"] = round(max_drawdown, 2)
        results["data_start"] = df.index[start_idx].isoformat()
        results["data_end"] = df.index[-1].isoformat()
        results["trades"] = trades

        self._display_results(results)
        self._save_results(results)

        return results

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------

    def _calculate_metrics(self, trades: List[Dict], final_balance: float) -> Dict:
        if not trades:
            return {
                "total_trades": 0,
                "win_rate": 0.0,
                "total_profit": 0.0,
                "profit_factor": 0.0,
                "sharpe_ratio": 0.0,
            }

        pnls = [t["pnl"] for t in trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]

        total_profit = sum(pnls)
        win_rate = len(wins) / len(pnls) * 100 if pnls else 0
        gross_profit = sum(wins) if wins else 0
        gross_loss = abs(sum(losses)) if losses else 0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")

        # Sharpe ratio (annualised, assume 252 trading days, 288 5m bars/day)
        if len(pnls) > 1:
            mean_pnl = np.mean(pnls)
            std_pnl = np.std(pnls, ddof=1)
            sharpe = (mean_pnl / std_pnl) * np.sqrt(len(pnls)) if std_pnl > 0 else 0.0
        else:
            sharpe = 0.0

        return {
            "total_trades": len(trades),
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate": round(win_rate, 2),
            "total_profit": round(total_profit, 2),
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": round(profit_factor, 4) if profit_factor != float("inf") else 9999,
            "sharpe_ratio": round(sharpe, 4),
            "avg_win": round(np.mean(wins), 2) if wins else 0.0,
            "avg_loss": round(np.mean(losses), 2) if losses else 0.0,
        }

    # ------------------------------------------------------------------
    # Display
    # ------------------------------------------------------------------

    def _display_results(self, results: Dict) -> None:
        if not RICH_AVAILABLE:
            print("\n=== BACKTEST RESULTS ===")
            for k, v in results.items():
                if k != "trades":
                    print(f"  {k}: {v}")
            return

        console = Console()

        # Summary table
        table = Table(
            title="XAUUSD Scalping Bot — Backtest Results",
            box=box.DOUBLE_EDGE,
            border_style="yellow",
            show_header=True,
            header_style="bold cyan",
        )
        table.add_column("Metric", style="bold white", min_width=24)
        table.add_column("Value", justify="right", min_width=16)

        metric_rows = [
            ("Period", f"{results.get('data_start', '')[:10]} to {results.get('data_end', '')[:10]}"),
            ("Initial Balance", f"${results.get('initial_balance', 0):,.2f}"),
            ("Final Balance", f"${results.get('final_balance', 0):,.2f}"),
            ("Total Profit", f"${results.get('total_profit', 0):+,.2f}"),
            ("Total Trades", str(results.get("total_trades", 0))),
            ("Winning Trades", str(results.get("winning_trades", 0))),
            ("Losing Trades", str(results.get("losing_trades", 0))),
            ("Win Rate", f"{results.get('win_rate', 0):.1f}%"),
            ("Profit Factor", f"{results.get('profit_factor', 0):.4f}"),
            ("Sharpe Ratio", f"{results.get('sharpe_ratio', 0):.4f}"),
            ("Avg Win", f"${results.get('avg_win', 0):+.2f}"),
            ("Avg Loss", f"${results.get('avg_loss', 0):+.2f}"),
            ("Max Drawdown", f"{results.get('max_drawdown_pct', 0):.2f}%"),
        ]

        profit = results.get("total_profit", 0)
        for metric, value in metric_rows:
            if metric == "Total Profit":
                color = "green" if profit >= 0 else "red"
                table.add_row(metric, f"[{color}]{value}[/{color}]")
            elif metric == "Win Rate":
                wr = results.get("win_rate", 0)
                color = "green" if wr >= 50 else "red"
                table.add_row(metric, f"[{color}]{value}[/{color}]")
            else:
                table.add_row(metric, value)

        console.print()
        console.print(table)
        console.print()
        console.print(
            Panel(
                f"Results saved to [cyan]{self.RESULTS_FILE}[/cyan]",
                border_style="green",
            )
        )

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save_results(self, results: Dict) -> None:
        try:
            # Don't serialise the full trades list in the summary file unless small
            save_data = {k: v for k, v in results.items() if k != "trades"}
            save_data["trade_count"] = len(results.get("trades", []))
            save_data["generated_at"] = datetime.utcnow().isoformat()

            with open(self.RESULTS_FILE, "w", encoding="utf-8") as f:
                json.dump(save_data, f, indent=2)

            logger.info("Backtest results saved to %s", self.RESULTS_FILE)
        except Exception as exc:
            logger.error("_save_results error: %s", exc)


# ---------------------------------------------------------------------------
# CLI entry
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    bt = Backtester()
    bt.run()
