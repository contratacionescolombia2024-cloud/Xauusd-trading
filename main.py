#!/usr/bin/env python3
"""XAUUSD Scalping Bot - Main entry point"""

import argparse
import sys
from src.bot import TradingBot
from src.logger import setup_logger


def main():
    parser = argparse.ArgumentParser(description='XAUUSD Scalping Bot')
    parser.add_argument('--mode', choices=['live', 'paper'], default='paper',
                        help='Trading mode (default: paper)')
    parser.add_argument('--broker', choices=['oanda', 'mt5'], default='oanda',
                        help='Broker to use (default: oanda)')
    parser.add_argument('--dashboard', action='store_true',
                        help='Show terminal dashboard')
    parser.add_argument('--backtest', action='store_true',
                        help='Run in backtest mode')
    args = parser.parse_args()

    logger = setup_logger('xauusd_bot', log_file='logs/bot.log')
    logger.info(f"Starting XAUUSD Scalping Bot | Mode: {args.mode} | Broker: {args.broker}")

    if args.backtest:
        from backtest import Backtester
        bt = Backtester()
        bt.run()
        return

    bot = TradingBot(mode=args.mode, broker=args.broker, use_dashboard=args.dashboard)

    try:
        bot.run()
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
        bot.stop()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
