"""Roku TVs and players via the External Control Protocol (HTTP, port 8060, no pairing)."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

import aiohttp

from . import base
from .base import Driver, Offline, TVError

TIMEOUT = aiohttp.ClientTimeout(total=4)


def _xml(text: str) -> ET.Element:
    try:
        return ET.fromstring(text)
    except ET.ParseError as err:
        raise TVError("The Roku sent an unreadable reply") from err


class RokuDriver(Driver):
    key = "roku"
    label = "Roku"
    setup_help = (
        "On the Roku go to Settings > System > Advanced system settings > "
        "Control by mobile apps and set Network access to Default or Permissive."
    )
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.MUTE, base.CHANNEL,
        base.MEDIA, base.APPS, base.INPUTS, base.TEXT, base.NOW_PLAYING,
    })
    KEYMAP = {
        "POWER": "Power", "POWER_ON": "PowerOn", "POWER_OFF": "PowerOff",
        "UP": "Up", "DOWN": "Down", "LEFT": "Left", "RIGHT": "Right", "OK": "Select",
        "BACK": "Back", "HOME": "Home", "INFO": "Info", "MENU": "Info",
        "VOL_UP": "VolumeUp", "VOL_DOWN": "VolumeDown", "MUTE": "VolumeMute",
        "CH_UP": "ChannelUp", "CH_DOWN": "ChannelDown",
        "PLAY": "Play", "PAUSE": "Play", "PLAY_PAUSE": "Play",
        "REWIND": "Rev", "FAST_FORWARD": "Fwd", "PREV": "InstantReplay",
        "SEARCH": "Search", "BACKSPACE": "Backspace",
        **{f"DIGIT_{d}": f"Lit_{d}" for d in range(10)},
    }

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.info.get('port', 8060)}"

    async def _request(self, method: str, path: str) -> str:
        try:
            async with self.ctx.session.request(method, self.base_url + path, timeout=TIMEOUT) as resp:
                if resp.status == 403:
                    raise TVError("The Roku blocked this command. " + self.setup_help)
                if resp.status >= 400:
                    raise TVError(f"The Roku rejected the command (HTTP {resp.status})")
                return await resp.text()
        except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as err:
            self.set_status("offline", "Not reachable")
            raise Offline("The Roku is not reachable") from err

    async def poll(self) -> None:
        info = _xml(await self._request("GET", "/query/device-info"))
        get = lambda tag: (info.findtext(tag) or "").strip()  # noqa: E731
        mode = get("power-mode")
        self.state["power"] = "on" if mode in ("PowerOn", "") else "standby"
        self.state["is_tv"] = get("is-tv") == "true"
        self.info.update({
            "name": get("user-device-name") or get("friendly-device-name") or get("default-device-name"),
            "model": get("friendly-model-name") or get("model-name"),
            "vendor": get("vendor-name"),
            "mac": get("wifi-mac") or get("ethernet-mac"),
            "is_tv": self.state["is_tv"],
        })
        try:
            active = _xml(await self._request("GET", "/query/active-app"))
            app = active.find("app")
            self.state["app"] = (app.text or "").strip() if app is not None else None
            self.state["app_id"] = app.get("id") if app is not None else None
            player = _xml(await self._request("GET", "/query/media-player"))
            pstate = player.get("state", "")
            self.state["media"] = {
                "state": {"play": "playing", "pause": "paused", "buffer": "buffering"}.get(pstate, pstate or "idle"),
                "app": self.state["app"],
            }
        except TVError:
            pass
        self.set_status("ready")

    async def send_key(self, key: str) -> None:
        code = self.KEYMAP.get(key)
        if code is None:
            raise TVError(f"Roku has no {key} button")
        await self._request("POST", f"/keypress/{code}")

    async def power(self, on: bool | None) -> None:
        if not self.state.get("is_tv", True) and on is not None:
            # Players (sticks/boxes) have no power state; Home wakes the screen saver.
            return await self.send_key("HOME" if on else "POWER_OFF")
        await super().power(on)

    async def _apps(self) -> list[dict[str, Any]]:
        root = _xml(await self._request("GET", "/query/apps"))
        return [
            {"id": a.get("id"), "name": (a.text or "").strip(), "type": a.get("type")}
            for a in root.findall("app")
        ]

    async def get_apps(self) -> list[dict[str, Any]]:
        apps = [a for a in await self._apps() if a["type"] != "tvin"]
        self._apps_cache = apps
        return [{"id": a["id"], "name": a["name"], "icon": True} for a in apps]

    async def app_icon(self, app_id: str) -> tuple[bytes, str] | None:
        try:
            async with self.ctx.session.get(f"{self.base_url}/query/icon/{quote(app_id)}", timeout=TIMEOUT) as resp:
                if resp.status == 200:
                    return await resp.read(), resp.headers.get("Content-Type", "image/png")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
        return None

    async def launch_app(self, app_id: str) -> None:
        await self._request("POST", f"/launch/{quote(app_id)}")

    async def get_inputs(self) -> list[dict[str, Any]]:
        return [{"id": a["id"], "name": a["name"]} for a in await self._apps() if a["type"] == "tvin"]

    async def set_input(self, input_id: str) -> None:
        await self._request("POST", f"/launch/{quote(input_id)}")

    async def send_text(self, text: str) -> None:
        for ch in text:
            await self._request("POST", f"/keypress/Lit_{quote(ch, safe='')}")
