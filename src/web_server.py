"""Web server launcher — runs FastAPI with uvicorn."""

import threading

import uvicorn

from src.api import app, BOT_STATE  # noqa: F401  (re-export BOT_STATE for external use)


def run_server(host: str = "0.0.0.0", port: int = 8000) -> None:
    """Blocking call: run uvicorn in this thread."""
    uvicorn.run(app, host=host, port=port, log_level="warning")


def start_server_thread(host: str = "0.0.0.0", port: int = 8000) -> threading.Thread:
    """Start the web server in a background daemon thread and return it."""
    t = threading.Thread(
        target=run_server,
        args=(host, port),
        daemon=True,
        name="web-server",
    )
    t.start()
    return t
