"""Start TV Commander: a local server whose web page is the whole app."""

from __future__ import annotations

import argparse
import asyncio
import logging
import platform
import socket
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler

from . import APP_NAME, __version__
from .config import config_dir
from .manager import Manager
from .netutil import primary_ipv4
from .server import serve


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def _running_hub(port: int) -> str | None:
    """If TV Commander already runs on this PC (for example as the always-on hub), just open it."""
    import json
    import urllib.request
    url = f"http://127.0.0.1:{port}/"
    try:
        with urllib.request.urlopen(url + "api/info", timeout=1.5) as r:
            info = json.loads(r.read().decode())
        return url if info.get("app") == APP_NAME else None
    except Exception:  # noqa: BLE001
        return None


def main() -> None:
    parser = argparse.ArgumentParser(prog="tvcommander", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--browser", action="store_true", help=argparse.SUPPRESS)  # the only mode now
    parser.add_argument("--lan", action="store_true",
                        help="also allow phones/tablets on your network to use the remote")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--headless", action="store_true", help="run the server only (don't open the browser)")
    parser.add_argument("--hub", action="store_true",
                        help="always-on server for phones and browsers on your network (same as --lan --headless)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if args.hub:
        args.lan = args.headless = True

    log_file = config_dir() / "tvcommander.log"
    # Keeps at most ~3 MB of history: tvcommander.log plus .log.1 and .log.2.
    file_handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[file_handler] + ([logging.StreamHandler()] if sys.stderr else []),
        force=True,
    )
    for noisy in ("pychromecast", "zeroconf", "aiowebostv", "androidtvremote2", "adb_shell", "websockets",
                  "asyncio", "aiohttp.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log = logging.getLogger("tvcommander")
    log.info("---- %s %s starting (Python %s, %s, data in %s)", APP_NAME, __version__,
             platform.python_version(), platform.platform(terse=True), config_dir())

    if not args.lan and not args.headless:
        hub = _running_hub(args.port)
        if hub:
            log.info("TV Commander is already running here; opening it")
            webbrowser.open(hub)
            return

    port = args.port if args.lan else _free_port(args.port)
    bind = "0.0.0.0" if args.lan else "127.0.0.1"
    url = f"http://127.0.0.1:{port}/"

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    stop: asyncio.Event | None = None
    errors: list[BaseException] = []

    def run_server() -> None:
        nonlocal stop
        asyncio.set_event_loop(loop)
        stop = asyncio.Event()
        ready_evt = asyncio.Event()

        async def runner() -> None:
            task = asyncio.create_task(serve(Manager(), bind, port, args.lan, ready_evt, stop))
            waiter = asyncio.create_task(ready_evt.wait())
            await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                waiter.cancel()
                task.result()  # raises the startup error
            ready.set()
            await task

        try:
            loop.run_until_complete(runner())
        except BaseException as err:  # noqa: BLE001
            errors.append(err)
            ready.set()

    server_thread = threading.Thread(target=run_server, name="tvcommander-server", daemon=True)
    server_thread.start()
    ready.wait(30)
    if errors:
        log.error("Could not start the server: %r", errors[0])
        raise SystemExit(f"Could not start the server: {errors[0]}")
    log.info("Server listening on %s:%s%s", bind, port, " (phones/tablets allowed)" if args.lan else "")

    if args.lan:
        print(f"Phones and tablets on your network can open http://{primary_ipv4()}:{port}/")
    print(f"{APP_NAME} is running at {url}")

    def shutdown() -> None:
        log.info("Shutting down")
        if stop is not None:
            loop.call_soon_threadsafe(stop.set)
        server_thread.join(timeout=5)

    if not args.headless:
        webbrowser.open(url)
    try:
        server_thread.join()
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
