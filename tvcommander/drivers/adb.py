"""Amazon Fire TV (and any Android device with network debugging on) via ADB over TCP."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from . import base
from .base import Driver, Offline, PairingRequired, TVError

APP_NAMES = {
    "com.netflix.ninja": "Netflix", "com.amazon.avod": "Prime Video",
    "com.amazon.firebat": "Prime Video", "com.amazon.amazonvideo.livingroom": "Prime Video",
    "com.amazon.firetv.youtube": "YouTube", "com.google.android.youtube.tv": "YouTube",
    "com.disney.disneyplus": "Disney+", "com.hulu.plus": "Hulu", "com.hulu.livingroomplus": "Hulu",
    "com.wbd.stream": "Max", "com.hbo.hbonow": "Max", "com.apple.atve.amazon.appletv": "Apple TV",
    "com.cbs.ott": "Paramount+", "com.peacocktv.peacockandroid": "Peacock", "com.plexapp.android": "Plex",
    "com.spotify.tv.android": "Spotify", "tv.twitch.android.viewer": "Twitch",
    "com.amazon.tv.launcher": "Home", "com.amazon.tv.settings.v2": "Settings",
    "com.android.tv.settings": "Settings", "com.amazon.cloud9": "Silk Browser",
    "org.xbmc.kodi": "Kodi", "com.amazon.venezia": "Appstore",
}
HIDDEN = re.compile(r"^(com\.amazon\.(tv\.|device\.|ssm|dcp|kso|alexa|whisper|hedwig|tifobserver|vizzini|logan)|"
                    r"com\.android\.(?!vending|tv\.settings)|android$)")


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


class ADBDriver(Driver):
    key = "adb"
    label = "ADB (Fire TV / Android)"
    pairing = "prompt"
    pairing_help = (
        "On the TV turn on Settings > My Fire TV (or Device Preferences) > Developer options > "
        "ADB debugging. When you pair, choose 'Always allow' on the TV."
    )
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.MUTE, base.CHANNEL,
        base.MEDIA, base.APPS, base.TEXT,
    })
    KEYMAP = {
        "POWER": "KEYCODE_POWER", "POWER_ON": "KEYCODE_WAKEUP", "POWER_OFF": "KEYCODE_SLEEP",
        "UP": "KEYCODE_DPAD_UP", "DOWN": "KEYCODE_DPAD_DOWN", "LEFT": "KEYCODE_DPAD_LEFT",
        "RIGHT": "KEYCODE_DPAD_RIGHT", "OK": "KEYCODE_DPAD_CENTER", "BACK": "KEYCODE_BACK",
        "HOME": "KEYCODE_HOME", "MENU": "KEYCODE_MENU", "SETTINGS": "KEYCODE_SETTINGS",
        "INFO": "KEYCODE_INFO", "GUIDE": "KEYCODE_GUIDE", "INPUT": "KEYCODE_TV_INPUT",
        "SEARCH": "KEYCODE_SEARCH", "VOL_UP": "KEYCODE_VOLUME_UP", "VOL_DOWN": "KEYCODE_VOLUME_DOWN",
        "MUTE": "KEYCODE_VOLUME_MUTE", "CH_UP": "KEYCODE_CHANNEL_UP", "CH_DOWN": "KEYCODE_CHANNEL_DOWN",
        "PLAY": "KEYCODE_MEDIA_PLAY", "PAUSE": "KEYCODE_MEDIA_PAUSE", "PLAY_PAUSE": "KEYCODE_MEDIA_PLAY_PAUSE",
        "STOP": "KEYCODE_MEDIA_STOP", "REWIND": "KEYCODE_MEDIA_REWIND",
        "FAST_FORWARD": "KEYCODE_MEDIA_FAST_FORWARD", "NEXT": "KEYCODE_MEDIA_NEXT",
        "PREV": "KEYCODE_MEDIA_PREVIOUS", "RECORD": "KEYCODE_MEDIA_RECORD", "CC": "KEYCODE_CAPTIONS",
        "RED": "KEYCODE_PROG_RED", "GREEN": "KEYCODE_PROG_GREEN", "YELLOW": "KEYCODE_PROG_YELLOW",
        "BLUE": "KEYCODE_PROG_BLUE", "BACKSPACE": "KEYCODE_DEL", "EXIT": "KEYCODE_HOME",
        **{f"DIGIT_{d}": f"KEYCODE_{d}" for d in range(10)},
    }

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.device = None
        self._last_attempt = 0.0

    def is_paired(self) -> bool:
        return bool(self.creds.get("authorized"))

    def _signer(self):
        from adb_shell.auth.keygen import keygen
        from adb_shell.auth.sign_pythonrsa import PythonRSASigner

        key_path = self.ctx.config_dir / "adbkey"
        pub_path = self.ctx.config_dir / "adbkey.pub"
        if not key_path.exists() or not pub_path.exists():
            keygen(str(key_path))  # writes adbkey and adbkey.pub
        return PythonRSASigner(pub_path.read_text(), key_path.read_text())

    async def _connect(self, allow_prompt: bool = False):
        if self.device is not None and self.device.available:
            return self.device
        if not self.is_paired() and not allow_prompt:
            raise PairingRequired("Pair (allow ADB debugging) first")
        from adb_shell.adb_device_async import AdbDeviceTcpAsync

        async with self._lock:
            if self.device is not None and self.device.available:
                return self.device
            self._last_attempt = time.monotonic()
            signer = await asyncio.to_thread(self._signer)
            device = AdbDeviceTcpAsync(self.host, int(self.info.get("port", 5555)), default_transport_timeout_s=9.0)
            try:
                await device.connect(rsa_keys=[signer], auth_timeout_s=60 if allow_prompt else 3,
                                     transport_timeout_s=5)
            except Exception as err:
                try:
                    await device.close()
                except Exception:
                    pass
                if allow_prompt:
                    raise TVError("Could not connect. Turn on ADB debugging on the TV and choose Allow.") from err
                self.set_status("offline", "Not reachable")
                raise Offline("The device is not reachable over ADB") from err
            self.device = device
            if not self.is_paired():
                self.save_creds(authorized=True)
            self.set_status("ready")
            return device

    async def shell(self, command: str) -> str:
        device = await self._connect()
        try:
            return (await device.shell(command, read_timeout_s=8, timeout_s=10)) or ""
        except Exception as err:
            self.device = None
            raise Offline("Lost the ADB connection") from err

    async def poll(self) -> None:
        if not self.is_paired():
            return
        if self.device is None and time.monotonic() - self._last_attempt < 20:
            return
        try:
            out = await self.shell("dumpsys power | grep -m1 mWakefulness=; "
                                   "dumpsys window | grep -m1 mCurrentFocus")
        except TVError:
            self.state["power"] = "off"
            return
        wake = re.search(r"mWakefulness=(\w+)", out)
        if wake:
            self.state["power"] = "on" if wake.group(1) == "Awake" else "standby"
        focus = re.search(r"\s([a-zA-Z0-9_.]+)/", out)
        if focus:
            self.state["app_id"] = focus.group(1)
            self.state["app"] = APP_NAMES.get(focus.group(1), focus.group(1))

    async def pair_start(self) -> dict[str, Any]:
        await self.close()
        await self._connect(allow_prompt=True)
        return {"done": True}

    async def send_key(self, key: str) -> None:
        code = self.KEYMAP.get(key)
        if code is None:
            raise TVError(f"No {key} key over ADB")
        await self.shell(f"input keyevent {code}")

    async def media(self, action: str) -> None:
        await self.send_key(action)

    async def get_apps(self) -> list[dict[str, Any]]:
        out = await self.shell(
            "cmd package query-activities -a android.intent.action.MAIN "
            "-c android.intent.category.LEANBACK_LAUNCHER 2>/dev/null | grep packageName=")
        pkgs = sorted(set(re.findall(r"packageName=([\w.]+)", out)))
        if not pkgs:
            pkgs = sorted(set(re.findall(r"package:([\w.]+)", await self.shell("pm list packages -3"))))
        apps = [{"id": p, "name": APP_NAMES.get(p, p.split(".")[-1].replace("_", " ").title())}
                for p in pkgs if not HIDDEN.match(p)]
        return sorted(apps, key=lambda a: a["name"].lower())

    async def launch_app(self, app_id: str) -> None:
        if not re.fullmatch(r"[\w.]+", app_id):
            raise TVError("Invalid app id")
        out = await self.shell(f"monkey -p {app_id} -c android.intent.category.LEANBACK_LAUNCHER 1")
        if "No activities found" in out:
            await self.shell(f"monkey -p {app_id} -c android.intent.category.LAUNCHER 1")

    async def send_text(self, text: str) -> None:
        await self.shell("input text " + _quote(text.replace(" ", "%s")))

    async def close(self) -> None:
        device, self.device = self.device, None
        if device is not None:
            try:
                await device.close()
            except Exception:
                pass
