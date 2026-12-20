"""Generic UPnP/DLNA MediaRenderer: exact volume + mute on almost any smart TV.

Works without pairing on most Samsung, LG, Sony, Panasonic, Philips and Hisense sets."""

from __future__ import annotations

import asyncio
import re
from typing import Any
from xml.sax.saxutils import escape

import aiohttp

from . import base
from .base import Driver, Offline, TVError

TIMEOUT = aiohttp.ClientTimeout(total=4)
RC = "urn:schemas-upnp-org:service:RenderingControl:1"


class DLNADriver(Driver):
    key = "dlna"
    label = "DLNA / UPnP"
    caps = frozenset({base.VOLUME, base.VOLUME_SET, base.MUTE})

    blocked = False  # some TVs (e.g. LG) refuse control outside a DLNA session

    def supported_keys(self) -> set[str]:
        return set()

    def supports(self, cap: str) -> bool:
        return not self.blocked and super().supports(cap)

    async def _soap(self, action: str, args: dict[str, Any]) -> dict[str, str]:
        url = self.info.get("rc_url")
        if not url:
            raise TVError("This TV does not expose DLNA volume control")
        service = self.info.get("rc_type", RC)
        body_args = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args.items())
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">{body_args}</u:{action}></s:Body></s:Envelope>'
        )
        headers = {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'}
        try:
            async with self.ctx.session.post(url, data=body, headers=headers, timeout=TIMEOUT) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    code = re.search(r"<errorCode>(\d+)</errorCode>", text)
                    if code and code.group(1) in ("606", "401"):
                        self.blocked = True
                        self.set_status("unavailable", "This TV doesn't allow DLNA volume control")
                    raise TVError(f"The TV rejected {action} over DLNA")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            self.set_status("offline", "Not reachable")
            raise Offline("DLNA control is not reachable") from err
        return {m.group(1): m.group(2) for m in re.finditer(r"<(?:\w+:)?(\w+)>([^<]*)</", text)}

    async def poll(self) -> None:
        if self.blocked:
            return
        vol = await self._soap("GetVolume", {"InstanceID": 0, "Channel": "Master"})
        mute = await self._soap("GetMute", {"InstanceID": 0, "Channel": "Master"})
        if vol.get("CurrentVolume", "").isdigit():
            self.state["volume"] = int(vol["CurrentVolume"])
            self.state["volume_max"] = 100
        if "CurrentMute" in mute:
            self.state["muted"] = mute["CurrentMute"] in ("1", "true", "True")
        self.set_status("ready")

    async def set_volume(self, level: int) -> None:
        await self._soap("SetVolume", {"InstanceID": 0, "Channel": "Master",
                                       "DesiredVolume": max(0, min(100, int(level)))})
        self.state["volume"] = int(level)

    async def volume_step(self, up: bool) -> None:
        if self.state.get("volume") is None:
            await self.poll()
        await self.set_volume(int(self.state.get("volume") or 0) + (1 if up else -1))

    async def set_mute(self, mute: bool | None) -> None:
        if mute is None:
            mute = not bool(self.state.get("muted"))
        await self._soap("SetMute", {"InstanceID": 0, "Channel": "Master", "DesiredMute": int(bool(mute))})
        self.state["muted"] = bool(mute)
