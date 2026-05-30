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
    parser.add_argument('--web', action='store_true',
                        help='Launch web dashboard on http://localhost:8000')
    parser.add_argument('--port', type=int, default=8000,
                        help='Web server port (default: 8000)')
    args = parser.parse_args()

    logger = setup_logger('xauusd_bot', log_file='logs/bot.log')
    logger.info(f"Starting XAUUSD Scalping Bot | Mode: {args.mode} | Broker: {args.broker}")

    if args.backtest:
        from backtest import Backtester
        bt = Backtester()
        bt.run()
        return

    # Start web server if requested
    if args.web:
        from src.web_server import start_server_thread
        start_server_thread(host="0.0.0.0", port=args.port)
        print(f"Dashboard web en: http://localhost:{args.port}")
        logger.info(f"Web dashboard started on http://0.0.0.0:{args.port}")

    bot = TradingBot(mode=args.mode, broker=args.broker, use_dashboard=args.dashboard)

    # If web mode is active, keep BOT_STATE in sync with the bot instance
    if args.web:
        try:
            from src.api import BOT_STATE
            import src.api as _api_module
            _api_module.bot_instance = bot
            BOT_STATE['running'] = True
            BOT_STATE['mode'] = args.mode
            BOT_STATE['broker'] = args.broker
        except Exception as _e:
            logger.warning(f"Could not register bot with web API: {_e}")

    try:
        bot.run()
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
        bot.stop()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)
    finally:
        if args.web:
            try:
                from src.api import BOT_STATE
                BOT_STATE['running'] = False
                BOT_STATE['connected'] = False
            except Exception:
                pass


if __name__ == '__main__':
    main()
