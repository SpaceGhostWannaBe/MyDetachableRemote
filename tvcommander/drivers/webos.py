"""LG webOS TVs via the SSAP websocket API (port 3000/3001)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from . import base
from .base import Driver, Offline, PairingRequired, TVError


class WebOSDriver(Driver):
    key = "webos"
    label = "LG webOS"
    pairing = "prompt"
    pairing_help = "A prompt will appear on the TV. Use the TV remote to choose Accept."
    setup_help = (
        "To turn the TV on from the app, enable Settings > General > Devices > "
        "TV Management (or External Devices) > Turn on via Wi-Fi on the TV."
    )
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.VOLUME_SET, base.MUTE,
        base.CHANNEL, base.MEDIA, base.APPS, base.INPUTS, base.TEXT, base.NOTIFY, base.SCREEN,
    })
    KEYMAP = {
        "POWER": "POWER", "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT",
        "OK": "ENTER", "BACK": "BACK", "HOME": "HOME", "MENU": "MENU", "SETTINGS": "QMENU",
        "INFO": "INFO", "GUIDE": "GUIDE", "EXIT": "EXIT", "INPUT": "INPUT_HUB",
        "VOL_UP": "VOLUMEUP", "VOL_DOWN": "VOLUMEDOWN", "MUTE": "MUTE",
        "CH_UP": "CHANNELUP", "CH_DOWN": "CHANNELDOWN", "PLAY": "PLAY", "PAUSE": "PAUSE",
        "STOP": "STOP", "REWIND": "REWIND", "FAST_FORWARD": "FASTFORWARD", "RECORD": "RECORD",
        "CC": "CC", "RED": "RED", "GREEN": "GREEN", "YELLOW": "YELLOW", "BLUE": "BLUE",
        "BACKSPACE": "BACK",
        **{f"DIGIT_{d}": str(d) for d in range(10)},
    }

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.client = None
        self._last_attempt = 0.0

    def is_paired(self) -> bool:
        return bool(self.creds.get("client_key"))

    async def _connect(self, allow_prompt: bool = False):
        if self.client is not None and self.client.is_connected():
            return self.client
        if not self.is_paired() and not allow_prompt:
            raise PairingRequired("Pair with this LG TV first")
        import aiowebostv.webos_client as webos_client
        from aiowebostv import WebOsClient
        from aiowebostv.exceptions import WebOsTvPairError

        # Give people time to reach for the remote when the pairing prompt shows.
        webos_client.RECEIVE_TIMEOUT = 60
        async with self._lock:
            if self.client is not None and self.client.is_connected():
                return self.client
            await self._drop_client()
            self._last_attempt = time.monotonic()
            client = WebOsClient(self.host, self.creds.get("client_key"), connect_timeout=3)
            await client.register_state_update_callback(self._on_state)
            try:
                await asyncio.wait_for(client.connect(), 75 if allow_prompt else 10)
            except WebOsTvPairError as err:
                await self._safe_disconnect(client)
                raise TVError("The TV rejected pairing. Choose Accept on the TV and try again.") from err
            except (asyncio.TimeoutError, OSError, Exception) as err:
                await self._safe_disconnect(client)
                if allow_prompt and isinstance(err, asyncio.TimeoutError):
                    raise TVError("Timed out waiting for you to choose Accept on the TV") from err
                self.state["power"] = "off"
                self.set_status("offline", "Not reachable")
                raise Offline("The LG TV is not reachable (is it on?)") from err
            if client.client_key and client.client_key != self.creds.get("client_key"):
                self.save_creds(client_key=client.client_key)
            self.client = client
            self._read_info()
            self.set_status("ready")
            self._apply_state(client.tv_state)
            return client

    @staticmethod
    async def _safe_disconnect(client: Any) -> None:
        try:
            await client.disconnect()
        except Exception:
            pass

    async def _drop_client(self) -> None:
        if self.client is not None:
            await self._safe_disconnect(self.client)
            self.client = None

    def _read_info(self) -> None:
        info = self.client.tv_info
        system = info.system or {}
        if system.get("modelName"):
            self.info["model"] = system["modelName"]
        conn = info.connection or {}
        for section in ("wiredInfo", "wifiInfo"):
            mac = (conn.get(section) or {}).get("macAddress")
            if mac:
                self.info.setdefault("macs", {})[section] = mac

    async def _on_state(self, tv_state: Any) -> None:
        self._apply_state(tv_state)
        self.changed()

    def _apply_state(self, s: Any) -> None:
        self.state["power"] = "on" if s.is_on else "standby"
        self.state["volume"] = s.volume
        self.state["volume_max"] = (s.volume_status or {}).get("volumeMax", 100) or 100
        self.state["muted"] = s.muted
        app_id = s.current_app_id
        app = (s.apps or {}).get(app_id) if app_id else None
        current_input = next((i for i in (s.inputs or {}).values() if i.get("appId") == app_id), None)
        self.state["app_id"] = app_id
        self.state["app"] = (app or {}).get("title") or (current_input or {}).get("label") or app_id
        self.state["input"] = (current_input or {}).get("id")
        channel = s.current_channel or {}
        if app_id == "com.webos.app.livetv" and channel.get("channelName"):
            self.state["channel"] = f"{channel.get('channelNumber', '')} {channel['channelName']}".strip()
        else:
            self.state.pop("channel", None)
        playing = [m for m in (s.media_state or []) if m.get("playState")]
        if playing:
            st = playing[0].get("playState")
            self.state["media"] = {"state": {"playing": "playing", "paused": "paused"}.get(st, st)}
        else:
            self.state.pop("media", None)

    async def poll(self) -> None:
        if self.client is not None and self.client.is_connected():
            self._apply_state(self.client.tv_state)
            return
        if not self.is_paired():
            return
        # Reconnect at most every 20 s; the TV is usually just off.
        if time.monotonic() - self._last_attempt > 20:
            try:
                await self._connect()
            except TVError:
                pass

    async def pair_start(self) -> dict[str, Any]:
        await self._drop_client()
        self.creds.pop("client_key", None)
        await self._connect(allow_prompt=True)
        return {"done": True}

    async def _call(self, fn_name: str, *args: Any) -> Any:
        client = await self._connect()
        try:
            return await getattr(client, fn_name)(*args)
        except Exception as err:
            from aiowebostv.exceptions import WebOsTvCommandError

            if isinstance(err, WebOsTvCommandError):
                raise TVError(f"The TV refused that command ({err})") from err
            if isinstance(err, (asyncio.TimeoutError, OSError)) or not client.is_connected():
                await self._drop_client()
                raise Offline("Lost connection to the LG TV") from err
            raise

    async def send_key(self, key: str) -> None:
        name = self.KEYMAP.get(key)
        if name is None:
            raise TVError(f"LG has no {key} button")
        await self._call("button", name)

    async def power(self, on: bool | None) -> None:
        if on is None:
            on = self.state.get("power") != "on"
        if on:
            # Works when the TV is in screen-off / quick-start standby; WoL handles the rest.
            try:
                await self._call("power_on")
            except TVError:
                if self.state.get("power") != "on":
                    raise
        else:
            await self._call("power_off")

    async def volume_step(self, up: bool) -> None:
        await self._call("volume_up" if up else "volume_down")

    async def set_volume(self, level: int) -> None:
        await self._call("set_volume", max(0, min(100, int(level))))

    async def set_mute(self, mute: bool | None) -> None:
        if mute is None:
            mute = not bool(self.state.get("muted"))
        await self._call("set_mute", bool(mute))

    async def channel_step(self, up: bool) -> None:
        await self._call("channel_up" if up else "channel_down")

    async def media(self, action: str) -> None:
        if action == "PLAY_PAUSE":
            action = "PAUSE" if self.state.get("media", {}).get("state") == "playing" else "PLAY"
        calls = {"PLAY": "play", "PAUSE": "pause", "STOP": "stop", "REWIND": "rewind",
                 "FAST_FORWARD": "fast_forward"}
        if action in calls:
            return await self._call(calls[action])
        await self.send_key(action)

    async def get_apps(self) -> list[dict[str, Any]]:
        client = await self._connect()
        apps = client.tv_state.apps or {}
        if not apps:
            await self._call("get_apps")
            apps = client.tv_state.apps or {}
        result = []
        self._apps_cache = []
        for app_id, app in apps.items():
            icon = app.get("largeIcon") or app.get("icon")
            self._apps_cache.append({"id": app_id, "_icon": icon})
            result.append({"id": app_id, "name": app.get("title", app_id), "icon": bool(icon)})
        return sorted(result, key=lambda a: a["name"].lower())

    async def launch_app(self, app_id: str) -> None:
        await self._call("launch_app", app_id)

    async def get_inputs(self) -> list[dict[str, Any]]:
        client = await self._connect()
        return [
            {"id": i.get("id"), "name": i.get("label") or i.get("id"), "connected": i.get("connected")}
            for i in (client.tv_state.inputs or {}).values()
        ]

    async def set_input(self, input_id: str) -> None:
        await self._call("set_input", input_id)

    async def send_text(self, text: str) -> None:
        from aiowebostv import endpoints as ep

        client = await self._connect()
        try:
            await client.request(ep.INSERT_TEXT, {"text": text, "replace": 0})
        except Exception as err:
            raise TVError("Open a search box or text field on the TV first") from err

    async def notify(self, message: str) -> None:
        await self._call("send_message", message)

    async def screenshot(self) -> tuple[bytes, str]:
        # The TV saves a 960x540 JPEG and returns its URL on the TV itself (port 3001).
        # Copy-protected apps (Netflix and other streaming services) capture as black.
        result = await self._call("request", "tv/executeOneShot", {})
        uri = (result or {}).get("imageUri")
        if not uri:
            raise TVError("The TV didn't return a screen capture")
        image = await self.fetch_icon(uri)  # only fetches from the TV's own address
        if not image:
            raise TVError("Couldn't download the screen capture from the TV")
        return image[0], "image/jpeg"

    async def close(self) -> None:
        await self._drop_client()
