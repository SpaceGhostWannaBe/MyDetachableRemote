"""Runs the TV Commander server inside the Android app.

The app's Java side calls start() once per process, then shows http://127.0.0.1:<port>/ in a WebView.
The server listens on the network too, but only so TVs can fetch spoken clips and Plex streams
(media_only): everything else answers to this phone alone.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import tempfile
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None
_stop: asyncio.Event | None = None
_port = 0
log = logging.getLogger("tvcommander.android")


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("0.0.0.0", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def _phone_voice(cache_dir: str):
    """Speak on the TV with the phone's own text-to-speech (Lemonade only runs on a PC)."""
    from java import jclass

    speech = jclass("io.github.tvcommander.Speech")

    def make(text: str, voice: str | None) -> bytes:
        fd, path = tempfile.mkstemp(suffix=".wav", dir=cache_dir)
        os.close(fd)
        try:
            error = speech.synthesize(text, voice or "", path)
            if error:
                from tvcommander.drivers import TVError
                raise TVError(str(error))
            return Path(path).read_bytes()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    async def backend(text: str, voice: str | None) -> bytes:
        return await asyncio.to_thread(make, text, voice)

    voices = [(str(v[0]), str(v[1])) for v in speech.voices()] or [("", "Phone voice")]
    return backend, voices


def start(home: str, cache_dir: str, preferred_port: int = 8765) -> int:
    """Start the server (once) and return its port. Raises if it can't start."""
    global _loop, _stop, _port
    with _lock:
        if _port:
            return _port
        os.environ["TVCOMMANDER_HOME"] = home
        os.environ["TVCOMMANDER_PLATFORM"] = "android"
        os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")

        handler = RotatingFileHandler(Path(home) / "tvcommander.log", maxBytes=1_000_000, backupCount=2,
                                      encoding="utf-8")
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                            handlers=[handler, logging.StreamHandler()], force=True)
        for noisy in ("pychromecast", "zeroconf", "aiowebostv", "androidtvremote2", "adb_shell", "websockets",
                      "asyncio", "aiohttp.access"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        import platform

        from tvcommander import APP_NAME, __version__, tts
        from tvcommander.manager import Manager
        from tvcommander.server import serve

        log.info("---- %s %s starting on Android (Python %s, data in %s)", APP_NAME, __version__,
                 platform.python_version(), home)
        try:
            backend, voices = _phone_voice(cache_dir)
            tts.use_backend(backend, voices, "wav")
        except Exception:  # noqa: BLE001 - Speak just reports the voice as missing
            log.exception("The phone's text-to-speech isn't available")

            async def no_voice(_text: str, _voice: str | None) -> bytes:
                from tvcommander.drivers import TVError
                raise TVError("This phone has no text-to-speech voice. Add one in Android Settings › Text-to-speech")

            tts.use_backend(no_voice, [("", "Phone voice")], "wav")

        port = _free_port(preferred_port)
        loop = asyncio.new_event_loop()
        ready = threading.Event()
        errors: list[BaseException] = []

        def run() -> None:
            global _stop
            asyncio.set_event_loop(loop)
            _stop = asyncio.Event()
            ready_evt = asyncio.Event()

            async def runner() -> None:
                task = asyncio.create_task(serve(Manager(), "0.0.0.0", port, False, ready_evt, _stop,
                                                 media_only=True))
                waiter = asyncio.create_task(ready_evt.wait())
                await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
                if task.done():
                    waiter.cancel()
                    task.result()
                ready.set()
                await task

            try:
                loop.run_until_complete(runner())
            except BaseException as err:  # noqa: BLE001
                log.exception("The server stopped")
                errors.append(err)
                ready.set()

        threading.Thread(target=run, name="tvcommander-server", daemon=True).start()
        ready.wait(60)
        if errors:
            raise RuntimeError(f"Could not start the server: {errors[0]}")
        if not ready.is_set():
            raise RuntimeError("The server took too long to start")
        _loop, _port = loop, port
        log.info("Server listening on port %s", port)
        return port


def idle_seconds() -> float:
    """Seconds since anything (the page, or a TV fetching a stream) last asked the server for something."""
    from tvcommander.server import idle_seconds as idle
    return idle()


def stop() -> None:
    """Stop the server; the app ends its process right after."""
    if _loop is not None and _stop is not None:
        _loop.call_soon_threadsafe(_stop.set)
