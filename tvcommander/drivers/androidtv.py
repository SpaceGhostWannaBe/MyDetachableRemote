"""Android TV / Google TV (Sony, TCL, Hisense, Philips, Sharp, Chromecast with Google TV,
NVIDIA Shield, ...) via the Android TV Remote protocol v2 (ports 6466/6467)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from . import base
from .base import Driver, Offline, PairingRequired, TVError

# Android TV can't list installed apps over this protocol, so offer the common ones.
# Package names launch the app; anything with "://" is opened as a link.
POPULAR_APPS = [
    ("com.netflix.ninja", "Netflix"),
    ("com.google.android.youtube.tv", "YouTube"),
    ("com.amazon.amazonvideo.livingroom", "Prime Video"),
    ("com.disney.disneyplus", "Disney+"),
    ("com.hulu.livingroomplus", "Hulu"),
    ("com.wbd.stream", "Max"),
    ("com.apple.atve.androidtv.appletv", "Apple TV"),
    ("com.cbs.ott", "Paramount+"),
    ("com.peacocktv.peacockandroid", "Peacock"),
    ("com.google.android.youtube.tvunplugged", "YouTube TV"),
    ("com.plexapp.android", "Plex"),
    ("com.spotify.tv.android", "Spotify"),
    ("tv.twitch.android.app", "Twitch"),
    ("com.android.vending", "Play Store"),
    ("com.android.tv.settings", "Settings"),
]
APP_NAMES = dict(POPULAR_APPS)


class AndroidTVDriver(Driver):
    key = "androidtv"
    label = "Android TV / Google TV"
    pairing = "code"
    pairing_help = "A code will appear on the TV. Type it here."
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.MUTE, base.CHANNEL,
        base.MEDIA, base.APPS, base.TEXT,
    })
    KEYMAP = {
        "POWER": "POWER", "POWER_ON": "WAKEUP", "POWER_OFF": "SLEEP",
        "UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT",
        "OK": "DPAD_CENTER", "BACK": "BACK", "HOME": "HOME", "MENU": "MENU", "SETTINGS": "SETTINGS",
        "INFO": "INFO", "GUIDE": "GUIDE", "INPUT": "TV_INPUT", "SEARCH": "SEARCH",
        "VOL_UP": "VOLUME_UP", "VOL_DOWN": "VOLUME_DOWN", "MUTE": "VOLUME_MUTE",
        "CH_UP": "CHANNEL_UP", "CH_DOWN": "CHANNEL_DOWN",
        "PLAY": "MEDIA_PLAY", "PAUSE": "MEDIA_PAUSE", "PLAY_PAUSE": "MEDIA_PLAY_PAUSE",
        "STOP": "MEDIA_STOP", "REWIND": "MEDIA_REWIND", "FAST_FORWARD": "MEDIA_FAST_FORWARD",
        "NEXT": "MEDIA_NEXT", "PREV": "MEDIA_PREVIOUS", "RECORD": "MEDIA_RECORD",
        "CC": "CAPTIONS", "RED": "PROG_RED", "GREEN": "PROG_GREEN", "YELLOW": "PROG_YELLOW",
        "BLUE": "PROG_BLUE", "BACKSPACE": "DEL", "EXIT": "HOME",
        **{f"DIGIT_{d}": str(d) for d in range(10)},
    }

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.remote = None
        self._pairing_remote = None
        self._last_attempt = 0.0

    def is_paired(self) -> bool:
        return bool(self.creds.get("paired"))

    def _make_remote(self):
        from androidtvremote2 import AndroidTVRemote

        return AndroidTVRemote(
            client_name="TV Commander",
            certfile=str(self.ctx.config_dir / "androidtv_cert.pem"),
            keyfile=str(self.ctx.config_dir / "androidtv_key.pem"),
            host=self.host,
            api_port=int(self.info.get("port", 6466)),
            pair_port=int(self.info.get("pair_port", 6467)),
        )

    async def _connect(self):
        if self.remote is not None:
            if self.status == "ready":
                return self.remote
            raise Offline("Reconnecting to the Android TV (is it on?)")
        if not self.is_paired():
            raise PairingRequired("Pair with this Android TV first")
        from androidtvremote2 import CannotConnect, ConnectionClosed, InvalidAuth

        async with self._lock:
            if self.remote is not None and self.status == "ready":
                return self.remote
            self._last_attempt = time.monotonic()
            remote = self._make_remote()
            await remote.async_generate_cert_if_missing()
            try:
                await asyncio.wait_for(remote.async_connect(), 10)
            except InvalidAuth as err:
                remote.disconnect()
                self.clear_creds()
                self.set_status("needs_pairing", "The TV forgot this pairing")
                raise PairingRequired("The TV no longer recognises this app. Pair again.") from err
            except (CannotConnect, ConnectionClosed, asyncio.TimeoutError, OSError) as err:
                remote.disconnect()
                self.set_status("offline", "Not reachable")
                raise Offline("The Android TV is not reachable (is it on?)") from err
            remote.add_is_on_updated_callback(lambda _v: self._refresh())
            remote.add_current_app_updated_callback(lambda _v: self._refresh())
            remote.add_volume_info_updated_callback(lambda _v: self._refresh())
            remote.add_is_available_updated_callback(self._on_available)
            remote.keep_reconnecting()
            self.remote = remote
            info = remote.device_info or {}
            if info.get("model"):
                self.info["model"] = info["model"]
                self.info["manufacturer"] = info.get("manufacturer")
            self.set_status("ready")
            self._refresh()
            return remote

    def _on_available(self, available: bool) -> None:
        self.set_status("ready" if available else "offline", None if available else "Connection lost")
        self._refresh()

    def _refresh(self) -> None:
        r = self.remote
        if r is None:
            return
        if r.is_on is not None:
            self.state["power"] = "on" if r.is_on else "standby"
        app = r.current_app
        self.state["app_id"] = app
        self.state["app"] = APP_NAMES.get(app or "", app)
        vol = r.volume_info
        if vol:
            self.state["volume"] = vol.get("level")
            self.state["volume_max"] = vol.get("max") or 100
            self.state["muted"] = vol.get("muted")
        self.changed()

    async def poll(self) -> None:
        if self.remote is not None:
            return  # keep_reconnecting() handles drops; callbacks push state
        if self.is_paired() and time.monotonic() - self._last_attempt > 20:
            try:
                await self._connect()
            except TVError:
                pass

    async def pair_start(self) -> dict[str, Any]:
        from androidtvremote2 import CannotConnect, ConnectionClosed

        await self.close()
        remote = self._make_remote()
        await remote.async_generate_cert_if_missing()
        try:
            await asyncio.wait_for(remote.async_start_pairing(), 15)
        except (CannotConnect, ConnectionClosed, asyncio.TimeoutError, OSError) as err:
            raise Offline("Could not start pairing. Make sure the TV is on.") from err
        self._pairing_remote = remote
        return {"needs_code": True, "message": "Enter the code shown on the TV"}

    async def pair_finish(self, code: str | None) -> None:
        from androidtvremote2 import ConnectionClosed, InvalidAuth

        remote = self._pairing_remote
        if remote is None:
            raise TVError("Start pairing first")
        try:
            await asyncio.wait_for(remote.async_finish_pairing((code or "").strip().upper()), 15)
        except InvalidAuth as err:
            raise TVError("That code was not accepted. Start again for a new code.") from err
        except (ConnectionClosed, asyncio.TimeoutError, OSError) as err:
            raise TVError("Pairing failed. Start again for a new code.") from err
        finally:
            remote.disconnect()
            self._pairing_remote = None
        self.save_creds(paired=True)
        await self._connect()

    def _send(self, command: str) -> None:
        if self.remote is None:
            raise Offline("Not connected")
        try:
            self.remote.send_key_command(command)
        except Exception as err:
            raise Offline("Lost connection to the Android TV") from err

    async def send_key(self, key: str) -> None:
        code = self.KEYMAP.get(key)
        if code is None:
            raise TVError(f"Android TV has no {key} button")
        await self._connect()
        self._send(code)

    async def power(self, on: bool | None) -> None:
        await self._connect()
        if on is None:
            return self._send("POWER")
        if self.remote.is_on is not None and self.remote.is_on == on:
            return
        self._send("POWER")

    async def media(self, action: str) -> None:
        await self.send_key(action)

    async def get_apps(self) -> list[dict[str, Any]]:
        return [{"id": pkg, "name": name} for pkg, name in POPULAR_APPS]

    async def launch_app(self, app_id: str) -> None:
        await self._connect()
        try:
            self.remote.send_launch_app_command(app_id)
        except Exception as err:
            raise Offline("Lost connection to the Android TV") from err

    async def send_text(self, text: str) -> None:
        await self._connect()
        try:
            self.remote.send_text(text)
        except Exception as err:
            raise TVError("Open a text field on the TV first") from err

    async def close(self) -> None:
        for r in (self.remote, self._pairing_remote):
            if r is not None:
                try:
                    r.disconnect()
                except Exception:
                    pass
        self.remote = None
        self._pairing_remote = None
