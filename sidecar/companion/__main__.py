"""Entry point: bind a random loopback port, print it as one JSON line, then serve."""
from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import threading

import uvicorn

from .api import create_app


def watch_parent() -> None:
    """Exit when the desktop app closes our stdin, even if it crashed."""
    try:
        while sys.stdin.buffer.read(1024):
            pass
    except (OSError, ValueError):
        pass
    os._exit(0)


def main() -> None:
    token = os.environ.get("COMPANION_TOKEN") or secrets.token_urlsafe(32)
    generated = "COMPANION_TOKEN" not in os.environ
    app = create_app(token)
    sock = socket.socket()
    if sys.platform != "win32":  # on Windows this flag would let another program share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", int(os.environ.get("COMPANION_PORT", "0"))))
    # Listen before announcing the port, so the window's first request queues instead of being refused.
    sock.listen(128)
    print(json.dumps({"port": sock.getsockname()[1], **({"token": token} if generated else {})}), flush=True)
    if os.environ.get("COMPANION_WATCH_STDIN"):
        threading.Thread(target=watch_parent, daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=2))
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
