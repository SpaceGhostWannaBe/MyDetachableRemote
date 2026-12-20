"""Sony Bravia TVs via the Bravia REST API + IRCC (needs a Pre-Shared Key set on the TV)."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from . import base
from .base import Driver, Offline, PairingRequired, TVError

TIMEOUT = aiohttp.ClientTimeout(total=5)

IRCC_BODY = (
    '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
    '<u:X_SendIRCC xmlns:u="urn:schemas-sony-com:service:IRCC:1"><IRCCCode>{code}</IRCCCode>'
    "</u:X_SendIRCC></s:Body></s:Envelope>"
)


class SonyDriver(Driver):
    key = "sony"
    label = "Sony Bravia"
    pairing = "psk"
    pairing_help = (
        "On the TV open Settings > Network & Internet > Home network > IP control. "
        "Set Authentication to 'Normal and Pre-Shared Key', choose a Pre-Shared Key "
        "(for example 0000), turn on Remote start, then type the same key here."
    )
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.VOLUME_SET, base.MUTE,
        base.CHANNEL, base.MEDIA, base.APPS, base.INPUTS, base.TEXT,
    })
    # Generic key -> candidate IRCC names (first one the TV knows wins).
    KEYMAP = {
        "POWER": ["TvPower", "Power"], "POWER_OFF": ["PowerOff"],
        "UP": ["Up"], "DOWN": ["Down"], "LEFT": ["Left"], "RIGHT": ["Right"],
        "OK": ["Confirm", "DpadCenter"], "BACK": ["Return", "Back"], "HOME": ["Home"],
        "MENU": ["ActionMenu", "Options", "SyncMenu"], "SETTINGS": ["ActionMenu", "Options"],
        "INFO": ["Display"], "GUIDE": ["GGuide", "EPG"], "EXIT": ["Exit"], "INPUT": ["Input"],
        "VOL_UP": ["VolumeUp"], "VOL_DOWN": ["VolumeDown"], "MUTE": ["Mute"],
        "CH_UP": ["ChannelUp"], "CH_DOWN": ["ChannelDown"], "PLAY": ["Play"], "PAUSE": ["Pause"],
        "STOP": ["Stop"], "REWIND": ["Rewind"], "FAST_FORWARD": ["Forward"], "NEXT": ["Next"],
        "PREV": ["Prev"], "RECORD": ["Rec"], "CC": ["ClosedCaption", "Subtitle"],
        "RED": ["Red"], "GREEN": ["Green"], "YELLOW": ["Yellow"], "BLUE": ["Blue"],
        "SEARCH": ["GooglePlay", "Search"], "BACKSPACE": ["Return"],
        **{f"DIGIT_{d}": [f"Num{d}"] for d in range(10)},
    }

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self._ircc: dict[str, str] = {}

    def is_paired(self) -> bool:
        return bool(self.creds.get("psk"))

    async def _rpc(self, service: str, method: str, params: Any = None, version: str = "1.0",
                   psk: str | None = None) -> Any:
        psk = psk if psk is not None else self.creds.get("psk")
        headers = {"X-Auth-PSK": psk} if psk else {}
        body = {"method": method, "id": 1, "params": [] if params is None else [params], "version": version}
        try:
            async with self.ctx.session.post(f"http://{self.host}/sony/{service}", json=body,
                                             headers=headers, timeout=TIMEOUT) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            self.set_status("offline", "Not reachable")
            raise Offline("The Sony TV is not reachable") from err
        if "error" in data:
            code, msg = (data["error"] + [None, None])[:2]
            if code in (401, 403):
                raise PairingRequired("The Pre-Shared Key was not accepted")
            if code == 40005:
                raise TVError("The TV is in standby")
            raise TVError(f"The TV refused {method} ({msg or code})")
        result = data.get("result") or [None]
        return result[0] if len(result) == 1 else result

    async def _ircc_codes(self) -> dict[str, str]:
        if not self._ircc:
            result = await self._rpc("system", "getRemoteControllerInfo")
            entries = result[1] if isinstance(result, list) and len(result) > 1 else []
            self._ircc = {e["name"].lower(): e["value"] for e in entries if "name" in e}
        return self._ircc

    async def poll(self) -> None:
        power = await self._rpc("system", "getPowerStatus")
        self.state["power"] = "on" if (power or {}).get("status") == "active" else "standby"
        if not self.is_paired():
            return
        if self.state["power"] == "on":
            try:
                vols = await self._rpc("audio", "getVolumeInformation")
                speaker = next((v for v in vols or [] if v.get("target") == "speaker"), (vols or [{}])[0])
                self.state.update(volume=speaker.get("volume"), muted=speaker.get("mute"),
                                  volume_max=speaker.get("maxVolume", 100))
                playing = await self._rpc("avContent", "getPlayingContentInfo")
                self.state["input"] = (playing or {}).get("uri")
                self.state["app"] = (playing or {}).get("title")
            except TVError:
                self.state.pop("app", None)
        self.set_status("ready")

    async def pair_finish(self, code: str | None) -> None:
        psk = (code or "").strip()
        if not psk:
            raise TVError("Enter the Pre-Shared Key you set on the TV")
        await self._rpc("system", "getSystemInformation", psk=psk)  # needs a valid key
        self.save_creds(psk=psk)
        self.set_status("ready")

    async def pair_start(self) -> dict[str, Any]:
        return {"needs_code": True, "message": self.pairing_help}

    async def send_key(self, key: str) -> None:
        codes = await self._ircc_codes()
        names = self.KEYMAP.get(key, [])
        code = next((codes[n.lower()] for n in names if n.lower() in codes), None)
        if code is None:
            raise TVError(f"This Sony TV has no {key} button")
        headers = {
            "SOAPACTION": '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"',
            "Content-Type": 'text/xml; charset="utf-8"',
            "X-Auth-PSK": self.creds.get("psk", ""),
        }
        try:
            async with self.ctx.session.post(f"http://{self.host}/sony/IRCC", data=IRCC_BODY.format(code=code),
                                             headers=headers, timeout=TIMEOUT) as resp:
                if resp.status in (401, 403):
                    raise PairingRequired("The Pre-Shared Key was not accepted")
                if resp.status >= 400:
                    raise TVError(f"The TV rejected {key}")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise Offline("The Sony TV is not reachable") from err

    async def power(self, on: bool | None) -> None:
        if on is None:
            on = self.state.get("power") != "on"
        await self._rpc("system", "setPowerStatus", {"status": bool(on)})
        self.state["power"] = "on" if on else "standby"

    async def volume_step(self, up: bool) -> None:
        await self._rpc("audio", "setAudioVolume", {"target": "speaker", "volume": "+1" if up else "-1"})

    async def set_volume(self, level: int) -> None:
        await self._rpc("audio", "setAudioVolume", {"target": "speaker", "volume": str(int(level))})

    async def set_mute(self, mute: bool | None) -> None:
        if mute is None:
            mute = not bool(self.state.get("muted"))
        await self._rpc("audio", "setAudioMute", {"status": bool(mute)})

    async def get_apps(self) -> list[dict[str, Any]]:
        apps = await self._rpc("appControl", "getApplicationList") or []
        self._apps_cache = [{"id": a["uri"], "_icon": a.get("icon")} for a in apps if a.get("uri")]
        return [{"id": a["uri"], "name": a.get("title", a["uri"]), "icon": bool(a.get("icon"))}
                for a in apps if a.get("uri")]

    async def launch_app(self, app_id: str) -> None:
        await self._rpc("appControl", "setActiveApp", {"uri": app_id})

    async def get_inputs(self) -> list[dict[str, Any]]:
        inputs = await self._rpc("avContent", "getCurrentExternalInputsStatus") or []
        return [{"id": i["uri"], "name": i.get("label") or i.get("title") or i["uri"],
                 "connected": i.get("connection")} for i in inputs if i.get("uri")]

    async def set_input(self, input_id: str) -> None:
        await self._rpc("avContent", "setPlayContent", {"uri": input_id})

    async def send_text(self, text: str) -> None:
        await self._rpc("appControl", "setTextForm", text)
