"""Samsung Tizen smart TVs (2016+) via the websocket remote API on port 8001/8002."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from . import base
from .base import Driver, Offline, PairingRequired, TVError

TIMEOUT = aiohttp.ClientTimeout(total=4)

# Used when the TV does not report its installed apps (many 2020+ models).
KNOWN_APPS = [
    ("3201907018807", "Netflix"), ("111299001912", "YouTube"), ("3201910019365", "Prime Video"),
    ("3201901017640", "Disney+"), ("3201601007625", "Hulu"), ("3202301029760", "Max"),
    ("3201807016597", "Apple TV"), ("3201606009684", "Spotify"), ("3201512006963", "Plex"),
    ("3201710015037", "Paramount+"), ("3202010022079", "Internet"),
]


class SamsungDriver(Driver):
    key = "samsung"
    label = "Samsung Tizen"
    pairing = "prompt"
    pairing_help = "A prompt will appear on the TV. Use the TV remote to choose Allow."
    setup_help = (
        "If pairing never appears, check Settings > General > External Device Manager > "
        "Device Connection Manager on the TV and set Access Notification to First Time Only."
    )
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.MUTE, base.CHANNEL,
        base.MEDIA, base.APPS, base.TEXT,
    })
    KEYMAP = {
        "POWER": "KEY_POWER", "POWER_OFF": "KEY_POWER",
        "UP": "KEY_UP", "DOWN": "KEY_DOWN", "LEFT": "KEY_LEFT", "RIGHT": "KEY_RIGHT",
        "OK": "KEY_ENTER", "BACK": "KEY_RETURN", "HOME": "KEY_HOME", "MENU": "KEY_MENU",
        "SETTINGS": "KEY_MENU", "INFO": "KEY_INFO", "GUIDE": "KEY_GUIDE", "EXIT": "KEY_EXIT",
        "INPUT": "KEY_SOURCE", "VOL_UP": "KEY_VOLUP", "VOL_DOWN": "KEY_VOLDOWN", "MUTE": "KEY_MUTE",
        "CH_UP": "KEY_CHUP", "CH_DOWN": "KEY_CHDOWN", "PLAY": "KEY_PLAY", "PAUSE": "KEY_PAUSE",
        "STOP": "KEY_STOP", "REWIND": "KEY_REWIND", "FAST_FORWARD": "KEY_FF", "RECORD": "KEY_REC",
        "CC": "KEY_CAPTION", "RED": "KEY_RED", "GREEN": "KEY_GREEN", "YELLOW": "KEY_YELLOW",
        "BLUE": "KEY_CYAN", "BACKSPACE": "KEY_RETURN",
        **{f"DIGIT_{d}": f"KEY_{d}" for d in range(10)},
    }

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.remote = None

    def is_paired(self) -> bool:
        # 2016-2017 models talk plain ws on 8001 and need no token.
        return bool(self.creds.get("token")) or self.info.get("port") == 8001

    async def _rest(self) -> dict[str, Any]:
        url = f"http://{self.host}:8001/api/v2/"
        try:
            async with self.ctx.session.get(url, timeout=TIMEOUT) as resp:
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise Offline("The Samsung TV is not reachable") from err

    async def poll(self) -> None:
        try:
            data = await self._rest()
        except Offline:
            self.state["power"] = "off"
            self.set_status("offline", "Not reachable")
            return
        dev = data.get("device", {})
        power = (dev.get("PowerState") or "on").lower()
        self.state["power"] = "on" if power == "on" else "standby"
        self.info.update({
            "name": dev.get("name") or data.get("name"),
            "model": dev.get("modelName"),
            "mac": dev.get("wifiMac"),
        })
        if "port" not in self.info:
            self.info["port"] = 8002 if str(dev.get("TokenAuthSupport")).lower() == "true" else 8001
        if self.is_paired():
            self.set_status("ready")

    async def _connect(self, allow_prompt: bool = False):
        if self.remote is not None and self.remote.is_alive():
            return self.remote
        if not self.is_paired() and not allow_prompt:
            raise PairingRequired("Pair with this Samsung TV first")
        from samsungtvws.async_remote import SamsungTVWSAsyncRemote
        from samsungtvws.exceptions import UnauthorizedError

        port = int(self.info.get("port", 8002))
        remote = SamsungTVWSAsyncRemote(
            self.host, port=port, token=self.creds.get("token"), name="TV Commander",
            timeout=5, key_press_delay=0.05,
        )
        try:
            await asyncio.wait_for(remote.start_listening(self._on_event), 75 if allow_prompt else 8)
        except UnauthorizedError as err:
            await remote.close()
            raise TVError("The TV denied access. Choose Allow on the TV and try again.") from err
        except (OSError, asyncio.TimeoutError, Exception) as err:  # websockets raises many types
            try:
                await remote.close()
            except Exception:
                pass
            if isinstance(err, asyncio.TimeoutError) and allow_prompt:
                raise TVError("Timed out waiting for you to choose Allow on the TV") from err
            self.set_status("offline", "Not reachable")
            raise Offline("The Samsung TV is not reachable (is it on?)") from err
        if remote.token and remote.token != self.creds.get("token"):
            self.save_creds(token=remote.token)
        elif port == 8001:
            self.save_creds(token=None, legacy=True)
        self.remote = remote
        self.set_status("ready")
        return remote

    def _on_event(self, event: str, response: Any) -> None:
        if event == "ms.channel.clientDisconnect":
            self.changed()

    async def _send(self, command: Any) -> None:
        for attempt in (1, 2):
            remote = await self._connect()
            try:
                await remote.send_command(command)
                return
            except Exception as err:  # connection dropped; reconnect once
                self.remote = None
                if attempt == 2:
                    raise TVError("Lost connection to the Samsung TV") from err

    async def pair_start(self) -> dict[str, Any]:
        await self.close()
        await self._connect(allow_prompt=True)
        return {"done": True}

    async def send_key(self, key: str) -> None:
        from samsungtvws.remote import SendRemoteKey

        code = self.KEYMAP.get(key)
        if code is None:
            raise TVError(f"Samsung has no {key} button")
        await self._send(SendRemoteKey.click(code))

    async def power(self, on: bool | None) -> None:
        if on is None:
            return await self.send_key("POWER")
        try:
            await self.poll()
        except TVError:
            pass
        current = self.state.get("power")
        if on and current == "standby" or (not on and current == "on"):
            await self.send_key("POWER")

    async def get_apps(self) -> list[dict[str, Any]]:
        apps: list[dict[str, Any]] = []
        try:
            remote = await self._connect()
            listed = await asyncio.wait_for(remote.app_list(), 6) or []
            apps = [
                {"id": a.get("appId"), "name": a.get("name"), "app_type": a.get("app_type")}
                for a in listed if a.get("appId")
            ]
        except (TVError, asyncio.TimeoutError):
            pass
        if not apps:
            apps = [{"id": i, "name": n, "app_type": None} for i, n in KNOWN_APPS]
        self._apps_cache = apps
        return [{"id": a["id"], "name": a["name"]} for a in apps]

    async def launch_app(self, app_id: str) -> None:
        app = next((a for a in self._apps_cache if a["id"] == app_id), None)
        if app and app.get("app_type") is not None:
            from samsungtvws.remote import ChannelEmitCommand

            kind = "DEEP_LINK" if str(app["app_type"]) == "2" else "NATIVE_LAUNCH"
            return await self._send(ChannelEmitCommand.launch_app(app_id, kind))
        url = f"http://{self.host}:8001/api/v2/applications/{app_id}"
        try:
            async with self.ctx.session.post(url, timeout=TIMEOUT) as resp:
                if resp.status >= 400:
                    raise TVError("That app is not installed on this TV")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise Offline("The Samsung TV is not reachable") from err

    async def send_text(self, text: str) -> None:
        from samsungtvws.remote import SendInputEnd, SendInputString

        await self._send(SendInputString.send(text))
        await self._send(SendInputEnd())

    async def close(self) -> None:
        if self.remote is not None:
            try:
                await self.remote.close()
            except Exception:
                pass
            self.remote = None
