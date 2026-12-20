"""Common driver interface. Every TV protocol implements a subset of it.

Generic key names used across the app (drivers map them to native codes):
    POWER POWER_ON POWER_OFF UP DOWN LEFT RIGHT OK BACK HOME MENU INFO GUIDE EXIT
    SETTINGS INPUT VOL_UP VOL_DOWN MUTE CH_UP CH_DOWN PLAY PAUSE PLAY_PAUSE STOP
    REWIND FAST_FORWARD NEXT PREV RECORD SEARCH CC RED GREEN YELLOW BLUE
    DIGIT_0 .. DIGIT_9 BACKSPACE
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse

import aiohttp

if TYPE_CHECKING:
    from ..config import Store

# Capabilities a driver can advertise.
KEYS = "keys"
POWER_ON = "power_on"
POWER_OFF = "power_off"
VOLUME = "volume"            # step up / down
VOLUME_SET = "volume_set"    # absolute level
MUTE = "mute"
CHANNEL = "channel"
MEDIA = "media"
APPS = "apps"
INPUTS = "inputs"
TEXT = "text"
NOW_PLAYING = "now_playing"
NOTIFY = "notify"
SCREEN = "screen"            # capture what the TV is showing
SETTINGS = "settings"        # a few TV settings (sleep timer, picture mode, ...)
STATUS = "status"            # everything the TV reports about itself, to read (the "What's on" section)
PLAY_AUDIO = "play_audio"    # play an audio file from a URL (used by "Speak on the TV")
PLAY_VIDEO = "play_video"    # play a video stream from a URL (used by Plex)

MEDIA_ACTIONS = ("PLAY", "PAUSE", "PLAY_PAUSE", "STOP", "REWIND", "FAST_FORWARD", "NEXT", "PREV")


class TVError(Exception):
    """An error with a message that is safe and useful to show the user."""


class PairingRequired(TVError):
    pass


class Offline(TVError):
    pass


@dataclass
class Context:
    store: "Store"
    session: aiohttp.ClientSession
    changed: Callable[[str], None]  # call with a device id when its state changed
    config_dir: Path

    def save(self) -> None:
        self.store.save()


class Driver:
    key = "base"
    label = "Base"
    pairing: str | None = None   # None | "prompt" (accept on TV) | "code" (type code shown on TV) | "psk"
    pairing_help = ""
    setup_help = ""              # shown when the protocol cannot be reached
    caps: frozenset[str] = frozenset()
    KEYMAP: dict[str, Any] = {}

    def __init__(self, record: dict[str, Any], ctx: Context) -> None:
        self.rec = record
        self.ctx = ctx
        self.status = "idle"     # idle | ready | needs_pairing | offline | error
        self.error: str | None = None
        self.state: dict[str, Any] = {}
        self._apps_cache: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()

    # ----- helpers -------------------------------------------------------
    @property
    def host(self) -> str:
        return self.rec["host"]

    @property
    def info(self) -> dict[str, Any]:
        return self.rec.setdefault("protocols", {}).setdefault(self.key, {})

    @property
    def creds(self) -> dict[str, Any]:
        return self.rec.setdefault("credentials", {}).setdefault(self.key, {})

    def save_creds(self, **values: Any) -> None:
        self.creds.update(values)
        self.ctx.save()

    def clear_creds(self) -> None:
        self.rec.setdefault("credentials", {}).pop(self.key, None)
        self.ctx.save()

    def changed(self) -> None:
        self.ctx.changed(self.rec["id"])

    def set_status(self, status: str, error: str | None = None) -> None:
        if status != self.status or error != self.error:
            if status != self.status:
                logging.getLogger("tvcommander.connection").info(
                    "%s / %s: %s -> %s%s", self.rec.get("custom_name") or self.rec.get("name") or self.host,
                    self.label, self.status, status, f" ({error})" if error else "")
            self.status, self.error = status, error
            self.changed()

    def is_paired(self) -> bool:
        return self.pairing is None or bool(self.creds)

    def supports(self, cap: str) -> bool:
        return cap in self.caps

    def supported_keys(self) -> set[str]:
        return set(self.KEYMAP)

    def describe(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "pairing": self.pairing,
            "pairing_help": self.pairing_help,
            "setup_help": self.setup_help,
            "paired": self.is_paired(),
            "status": self.status if self.is_paired() else "needs_pairing",
            "error": self.error,
        }

    async def fetch_icon(self, url: str) -> tuple[bytes, str] | None:
        """Download an icon, but only from the TV itself."""
        if urlparse(url).hostname != self.host:
            return None
        try:
            async with self.ctx.session.get(url, timeout=aiohttp.ClientTimeout(total=4), ssl=False) as resp:
                if resp.status != 200:
                    return None
                return await resp.read(), resp.headers.get("Content-Type", "image/png")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    # ----- lifecycle -----------------------------------------------------
    async def poll(self) -> None:
        """Refresh self.state cheaply. Must never trigger a pairing prompt."""

    async def close(self) -> None:
        pass

    async def pair_start(self) -> dict[str, Any]:
        raise TVError(f"{self.label} does not need pairing")

    async def pair_finish(self, code: str | None) -> None:
        raise TVError(f"{self.label} does not need pairing")

    async def unpair(self) -> None:
        await self.close()
        self.clear_creds()
        self.set_status("needs_pairing" if self.pairing else "idle")

    # ----- commands (defaults built on send_key) -------------------------
    async def send_key(self, key: str) -> None:
        raise TVError(f"{self.label} cannot send {key}")

    async def power(self, on: bool | None) -> None:
        keys = self.supported_keys()
        if on is True and "POWER_ON" in keys:
            return await self.send_key("POWER_ON")
        if on is False and "POWER_OFF" in keys:
            return await self.send_key("POWER_OFF")
        if on is True and self.state.get("power") == "on":
            return
        if on is False and self.state.get("power") in ("off", "standby"):
            return
        await self.send_key("POWER")

    async def volume_step(self, up: bool) -> None:
        await self.send_key("VOL_UP" if up else "VOL_DOWN")

    async def set_volume(self, level: int) -> None:
        raise TVError(f"{self.label} cannot set an exact volume")

    async def set_mute(self, mute: bool | None) -> None:
        if mute is not None and self.state.get("muted") is mute:
            return
        await self.send_key("MUTE")

    async def channel_step(self, up: bool) -> None:
        await self.send_key("CH_UP" if up else "CH_DOWN")

    async def media(self, action: str) -> None:
        if action not in self.KEYMAP and action == "PLAY_PAUSE":
            action = "PAUSE" if self.state.get("media", {}).get("state") == "playing" else "PLAY"
        await self.send_key(action)

    async def get_apps(self) -> list[dict[str, Any]]:
        return []

    async def launch_app(self, app_id: str) -> None:
        raise TVError(f"{self.label} cannot launch apps")

    async def app_icon(self, app_id: str) -> tuple[bytes, str] | None:
        for app in self._apps_cache:
            if app.get("id") == app_id and app.get("_icon"):
                return await self.fetch_icon(app["_icon"])
        return None

    async def get_inputs(self) -> list[dict[str, Any]]:
        return []

    async def set_input(self, input_id: str) -> None:
        raise TVError(f"{self.label} cannot switch inputs")

    async def send_text(self, text: str) -> None:
        raise TVError(f"{self.label} cannot type text")

    async def notify(self, message: str) -> None:
        raise TVError(f"{self.label} cannot show messages")

    async def play_audio(self, url: str, title: str, content_type: str = "audio/mpeg") -> None:
        raise TVError(f"{self.label} cannot play audio")

    async def play_video(self, url: str, content_type: str, title: str, subtitle: str | None = None,
                         image: str | None = None) -> None:
        raise TVError(f"{self.label} cannot play video")

    async def get_status(self) -> list[dict[str, Any]]:
        """Everything the TV reports about itself, to read: groups, each a dict with a title and
        items, a list of [label, value] pairs. Nothing that changes the TV."""
        return []

    async def get_settings(self) -> list[dict[str, Any]]:
        """Quick settings: dicts with id, group, label, help and kind ("choice" with value and options,
        "range" with value, min, max and step, or "action")."""
        return []

    async def set_setting(self, setting_id: str, value: Any) -> None:
        raise TVError(f"{self.label} cannot change settings")

    async def screenshot(self) -> tuple[bytes, str]:
        """A picture of what the TV is showing: (image bytes, content type)."""
        raise TVError(f"{self.label} cannot capture the screen")


def friendly_error(exc: BaseException) -> str:
    if isinstance(exc, TVError):
        return str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        return "The TV did not respond in time"
    if isinstance(exc, (ConnectionRefusedError, aiohttp.ClientConnectorError)):
        return "The TV refused the connection (is it on?)"
    if isinstance(exc, OSError):
        return f"Network error: {exc.strerror or exc}"
    return f"{type(exc).__name__}: {exc}"
