"""PlayStation 5 / 4: status and running game (DDP, no login), plus wake-up and rest mode
for a PS5 linked through Remote Play (see remoteplay.py and docs/playstation-remote-play.md)."""

from __future__ import annotations

import json
import logging
from typing import Any

from . import base, ddp, remoteplay
from .base import Driver, TVError

log = logging.getLogger(__name__)


class PlayStationDriver(Driver):
    key = "playstation"
    label = "PlayStation"
    pairing = "psn"  # optional: status works without it; wake and rest mode need it
    pairing_help = ("Link with your PSN account and the code from the PS5 "
                    "(Settings > System > Remote Play > Link Device) to wake it and put it in rest mode.")
    setup_help = (
        "On the console turn on Settings > System > Remote Play > Enable Remote Play, and "
        "Settings > System > Power Saving > Features Available in Rest Mode > Stay Connected to the Internet."
    )
    caps = frozenset({base.NOW_PLAYING, base.POWER_ON, base.POWER_OFF})

    # Status needs no pairing, so the driver always counts as usable; power needs the link.
    def is_paired(self) -> bool:
        return True

    @property
    def linked(self) -> bool:
        return bool(self.creds.get("regist_key") and self.creds.get("rp_key"))

    def supports(self, cap: str) -> bool:
        if cap in (base.POWER_ON, base.POWER_OFF):
            return self.linked and self.info.get("console", "PS5") == "PS5"
        return cap in self.caps

    def describe(self) -> dict[str, Any]:
        info = super().describe()
        info["paired"] = self.linked
        info["has_account"] = bool(self.creds.get("account_id"))
        info["login_url"] = remoteplay.LOGIN_URL
        version = str(self.info.get("system_version") or "")
        if len(version) >= 4:  # 14230000 -> 14.23
            info["detail"] = f"System software {int(version[:2])}.{version[2:4]}"
        return info

    # ----- status ------------------------------------------------------------------
    async def poll(self) -> None:
        reply = await ddp.query(self.host)
        if reply is None:
            self.state = {}
            self.set_status("offline", "The console didn't answer. It may be fully off. " + self.setup_help)
            return
        self._apply(reply)
        self.set_status("ready")
        self.changed()

    def _apply(self, reply: dict[str, Any]) -> None:
        app = reply.get("running-app-name") or None
        self.state = {"power": reply["power"], "app": app, "app_id": reply.get("running-app-titleid") or None}
        changed = False
        for src, dst in (("host-type", "console"), ("host-name", "name"), ("system-version", "system_version")):
            if reply.get(src) and self.info.get(dst) != reply[src]:
                self.info[dst] = reply[src]
                changed = True
        if changed:
            self.ctx.save()

    # ----- power ---------------------------------------------------------------------
    async def power(self, on: bool | None) -> None:
        if not self.linked:
            raise TVError("Link the PS5 first (Info > Connections > PlayStation > Pair)")
        if on is None:
            on = self.state.get("power") != "on"
        if on:
            await remoteplay.wake(self.host, self.creds["regist_key"])
            log.info("%s: wake-up sent", self.host)
        else:
            if self.state.get("power") == "standby":
                return
            await remoteplay.standby(self.host, self.creds["regist_key"], self.creds["rp_key"])
            log.info("%s: rest mode requested", self.host)
            self.state["power"] = "standby"
            self.changed()

    # ----- linking (PSN sign-in + code from the PS5) --------------------------------
    async def pair_start(self) -> dict[str, Any]:
        return {
            "done": False, "needs_code": True, "login_url": remoteplay.LOGIN_URL,
            "has_account": bool(self.creds.get("account_id")),
            "message": "Sign in to PlayStation Network, then enter the code from the PS5.",
        }

    async def pair_finish(self, code: Any) -> None:
        """`code` is JSON: {"redirect_url": "...", "pin": "12345678"} (redirect_url optional once known)."""
        try:
            data = json.loads(code) if isinstance(code, str) else dict(code or {})
        except (ValueError, TypeError) as err:
            raise TVError("Missing sign-in details") from err
        account_id = self.creds.get("account_id")
        if data.get("redirect_url"):
            account_id = await remoteplay.fetch_account_id(self.ctx.session, str(data["redirect_url"]))
            self.save_creds(account_id=account_id)  # keep it, so re-linking only needs a new code
        if not account_id:
            raise TVError("Sign in to PlayStation Network first")
        result = await remoteplay.register(self.host, account_id, str(data.get("pin", "")).strip())
        self.save_creds(regist_key=result["regist_key"], rp_key=result["rp_key"])
        log.info("%s: linked for wake-up and rest mode", self.host)
        self.changed()

    async def unpair(self) -> None:
        self.clear_creds()
        self.changed()
