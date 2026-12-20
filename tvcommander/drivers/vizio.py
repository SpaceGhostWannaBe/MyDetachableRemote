"""Vizio SmartCast TVs (2016+) via the SmartCast HTTPS API (port 7345 or 9000).

Tested on ViziOS 1.8 (SmartCast API 3.9.1, WHD32M models, Dec 2026): keys, exact volume, app launch,
the settings in SETTINGS below and the Blank Screen action all work. Exit (9/0) is refused there."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiohttp

from . import base
from .base import Driver, Offline, PairingRequired, TVError

log = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=8)
SETTINGS_ROOT = "/menu_native/dynamic/tv_settings"
STATIC_ROOT = "/menu_native/static/tv_settings"
INFO_EVERY = 300  # seconds between reads of the TV Information page

# Apps that launch on ViziOS 1.8, checked one by one on a WHD32M (Prime Video did not launch).
# (id, name, NAME_SPACE, APP_ID, MESSAGE)
APPS: list[tuple[str, str, int, str, str | None]] = [
    ("home", "VIZIO Home", 4, "1", '{"app":"home","bundle":"bundles/home"}'),
    ("watchfree", "WatchFree+", 2, "3014", "http://127.0.0.1:12345/scfs/sctv/main.html#/watchfreeplus"),
    ("youtube", "YouTube", 5, "1", None),
    ("netflix", "Netflix", 3, "1", None),
    ("disney", "Disney+", 2, "75", None),
    ("hulu", "Hulu", 2, "3", None),
    ("peacock", "Peacock", 2, "88", None),
    ("paramount", "Paramount+", 2, "37", None),
    ("appletv", "Apple TV", 3, "4", None),
    ("plex", "Plex", 2, "9", None),
    ("tubi", "Tubi", 2, "61", None),
    ("pbskids", "PBS Kids", 2, "117", None),
    ("youtubetv", "YouTube TV", 5, "3", None),
    ("sling", "Sling TV", 2, "150", None),
]
# The TV reports name spaces 2 and 4 interchangeably for web apps.
_NS_ALIASES = {2: 4}

# The quick settings offered in the app: (id, group, path under tv_settings).
SETTINGS: list[tuple[str, str, str]] = [
    ("sleep_timer", "Timers & power", "system/sleep_timer"),
    ("auto_power_off", "Timers & power", "system/power/auto_power_off"),
    ("blank_screen", "Timers & power", "system/power/blank_screen"),
    ("picture_mode", "Picture", "picture/picture_mode"),
    ("backlight", "Picture", "picture/backlight"),
    ("dialogue_enhancer", "Sound", "audio/dialogue_enhancer"),
    ("volume_leveling", "Sound", "audio/volume_leveling"),
    ("surround_sound", "Sound", "audio/surround_sound"),
    ("closed_captions", "Captions", "accessibility/captions/closed_captions"),
]
SETTING_LABELS = {
    "sleep_timer": "Sleep timer", "auto_power_off": "Auto power off", "blank_screen": "Blank screen (sound only)",
    "picture_mode": "Picture mode", "backlight": "Brightness", "dialogue_enhancer": "ClearDialog",
    "volume_leveling": "Volume leveling", "surround_sound": "Surround sound", "closed_captions": "Closed captions",
}
SETTING_HELP = {
    "blank_screen": "Turns the picture off and keeps the sound. Press any button to bring it back.",
    "auto_power_off": "Turns the TV off after 10 minutes with no signal, for example on an empty HDMI input. "
                      "If the TV keeps switching itself off, set this to Off.",
}

# Fields read from the TV Information page for the Info tab: (path, CNAME, label).
DETAILS = [
    ("system/tv_information/tv", "vizios", "Software"),
    ("system/tv_information/tv", "scpl", "SmartCast API"),
    ("system/tv_information/network", "connection", "Connection"),
    ("system/tv_information/network", "wifi_signal_strength", "Wi-Fi signal"),
    ("cast", "device_name", "Name on the TV"),
]


def _ci(d: dict[str, Any] | None, key: str) -> Any:
    """Case-insensitive dict lookup (Vizio firmware varies in key case)."""
    if not isinstance(d, dict):
        return None
    for k, v in d.items():
        if k.lower() == key.lower():
            return v
    return None


# The TV's pages to read for "What's on": (group, page under tv_settings, CNAMEs to leave out).
# Left out: serial numbers and account ids, values another row already gives, and test patterns.
STATUS_PAGES: list[tuple[str, str, frozenset[str]]] = [
    ("Signal", "system/tv_information/video", frozenset()),
    ("Signal", "system/tv_information/channel", frozenset({"tuner_module"})),
    ("Picture", "picture", frozenset()),
    ("Picture", "picture/color", frozenset()),
    ("Picture", "picture/clarity", frozenset()),
    ("Picture", "picture/motion_control", frozenset()),
    ("Picture", "picture/advanced_picture", frozenset()),
    ("Picture", "hdmi_and_gaming", frozenset()),
    ("Sound", "audio", frozenset({"soundbar_settings"})),
    ("Sound", "audio/soundbar_info", frozenset({"serial_number"})),
    ("Inputs", "devices/name_input", frozenset()),
    ("Inputs", "system/manage_input_list/hide", frozenset()),
    ("Inputs", "system/power", frozenset({"usb_power", "power_indicator", "auto_power_off"})),
    ("Network", "system/tv_information/network", frozenset({"wifi_module"})),
    ("Captions and accessibility", "accessibility/captions", frozenset()),
    ("Captions and accessibility", "accessibility", frozenset()),
    ("Captions and accessibility", "channels", frozenset({"percent_complete"})),
    ("Power and timers", "system", frozenset({"menu_language", "tv_name"})),
    ("Power and timers", "system/power", frozenset({"input_at_power_on"})),
    ("Clock", "system/time", frozenset()),
    ("Remote", "system/tv_information/remote", frozenset()),
    ("This TV", "system", frozenset({"sleep_timer"})),
    ("This TV", "system/tv_information/tv", frozenset({"serial_number", "tv_name", "input"})),
    ("This TV", "system/tv_information/application", frozenset()),
    ("Privacy", "privacy_and_legal", frozenset()),
    ("Privacy", "privacy_and_legal/advertising", frozenset()),
]
_STATUS_TYPES = ("T_VALUE", "T_LIST", "T_STRING", "T_IP_ADDRESS", "T_MAC_ADDRESS", "T_TEXT_ENTRY", "T_DEVICE")
_STATUS_EMPTY = {"", "n/a", "none", "unknown", "0.0.0.0"}
_STATUS_ZERO_IS_EMPTY = {"frame_rate", "physical_channel", "frequency", "signal_strength"}  # no signal to measure
_STATUS_LABELS = {"backlight": "Brightness", "brightness": "Black level", "dialogue_enhancer": "ClearDialog",
                  "tv_speakers": "Audio out", "vizios": "Software", "scpl": "SmartCast API", "cast": "Cast software",
                  "sc_config": "SmartCast config", "wlan_mac": "Wi-Fi MAC", "rj45_mac_address": "Ethernet MAC",
                  "wifi_signal_strength": "Wi-Fi signal", "pref_dns_server": "DNS server",
                  "alt_dns_server": "Second DNS server", "vizio_viewing_data": "Viewing data sent to Vizio"}


def _status_row(item: Any, skip: frozenset[str]) -> list[str] | None:
    """[label, value] for one item of a settings page, or None for buttons, menus, hidden and empty ones."""
    if not isinstance(item, dict):
        return None
    cname = str(_ci(item, "CNAME") or "")
    kind = str(_ci(item, "TYPE") or "")
    if cname in skip or not kind.startswith(_STATUS_TYPES) or str(_ci(item, "HIDDEN") or "").upper() == "TRUE":
        return None
    value = _ci(item, "VALUE")
    if isinstance(value, dict):  # an input: {"NAME": "Xbox", ...}
        value = _ci(value, "NAME")
    text = " ".join(str(value if value is not None else "").split())
    text = "".join(ch for ch in text if ch.isprintable() and ch != "\ufffd")
    if text.lower() in _STATUS_EMPTY or (cname in _STATUS_ZERO_IS_EMPTY and text in ("0", "0.0")):
        return None
    if cname == "wifi_signal_strength":
        text = f"{text} of 100"
    if cname == "cast":
        text = text.split("|")[-1]
    label = _STATUS_LABELS.get(cname) or " ".join(str(_ci(item, "NAME") or cname).split())
    return [label, text[:120]]


def _app_key(ns: Any, app_id: Any) -> tuple[int, str]:
    try:
        n = int(ns)
    except (TypeError, ValueError):
        n = -1
    return _NS_ALIASES.get(n, n), str(app_id)


class VizioDriver(Driver):
    key = "vizio"
    label = "Vizio SmartCast"
    pairing = "code"
    pairing_help = "A 4-digit PIN will appear on the TV. Type it here."
    caps = frozenset({
        base.KEYS, base.POWER_ON, base.POWER_OFF, base.VOLUME, base.VOLUME_SET, base.MUTE, base.CHANNEL,
        base.MEDIA, base.INPUTS, base.APPS, base.SETTINGS, base.STATUS,
    })
    # Exit (9/0) is left out: ViziOS 1.8 answers "failure" to it.
    KEYMAP = {
        "FAST_FORWARD": (2, 0), "REWIND": (2, 1), "PAUSE": (2, 2), "PLAY": (2, 3),
        "DOWN": (3, 0), "LEFT": (3, 1), "OK": (3, 2), "RIGHT": (3, 7), "UP": (3, 8),
        "BACK": (4, 0), "HOME": (4, 15), "CC": (4, 4), "INFO": (4, 6), "MENU": (4, 8),
        "SETTINGS": (4, 8), "VOL_DOWN": (5, 0), "VOL_UP": (5, 1), "MUTE": (5, 4),
        "INPUT": (7, 1), "CH_DOWN": (8, 0), "CH_UP": (8, 1),
        "POWER_OFF": (11, 0), "POWER_ON": (11, 1), "POWER": (11, 2), "BACKSPACE": (4, 0),
    }
    BLOCKED_RETRY_DELAY = 0.7
    OFFLINE_AFTER = 2  # failed polls in a row before the TV counts as offline
    # A TV that has just woken up can accept a launch and then not open the app: check and resend.
    LAUNCH_CHECK_DELAY = 4.0
    LAUNCH_RETRIES = 2

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self._pair_token: Any = None
        self._challenge: Any = 1
        self._poll_failures = 0
        self._info_at = 0.0
        self._static: dict[str, dict[str, Any]] = {}
        self._launch_check: asyncio.Task[None] | None = None

    def is_paired(self) -> bool:
        return bool(self.creds.get("token"))

    @property
    def base_url(self) -> str:
        return f"https://{self.host}:{self.info.get('port', 7345)}"

    async def _req(self, method: str, path: str, body: dict[str, Any] | None = None,
                   auth: bool = True) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if auth:
            if not self.is_paired():
                raise PairingRequired("Pair with this Vizio TV first")
            headers["AUTH"] = self.creds["token"]
        try:
            async with self.ctx.session.request(method, self.base_url + path, json=body, headers=headers,
                                                ssl=False, timeout=TIMEOUT) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise Offline("The Vizio TV is not reachable") from err
        result = str(_ci(_ci(data, "STATUS"), "RESULT") or "").upper()
        if result in ("INVALID_AUTH_TOKEN", "AUTH_FAILED", "REQUIRES_PAIRING"):
            raise PairingRequired("The TV no longer accepts this pairing. Pair again.")
        if result == "BLOCKED":
            raise TVError("The TV ignored that just now. Vizio TVs do this for a moment after pairing "
                          "or while a screen is loading. Try again.")
        if result and result not in ("SUCCESS",):
            raise TVError(f"The Vizio TV said: {result.replace('_', ' ').lower()}")
        return data if isinstance(data, dict) else {}

    async def _reachable_req(self, *args: Any, **kw: Any) -> dict[str, Any]:
        """A command: a failure here means the TV is offline right now."""
        try:
            return await self._req(*args, **kw)
        except Offline:
            self.set_status("offline", "Not reachable")
            raise

    async def pair_start(self) -> dict[str, Any]:
        data = await self._reachable_req("PUT", "/pairing/start",
                                         {"DEVICE_ID": self.ctx.store.client_id, "DEVICE_NAME": "TV Commander"},
                                         auth=False)
        item = _ci(data, "ITEM") or {}
        self._pair_token = _ci(item, "PAIRING_REQ_TOKEN")
        self._challenge = _ci(item, "CHALLENGE_TYPE") or 1
        return {"needs_code": True, "message": "Enter the PIN shown on the TV"}

    async def pair_finish(self, code: str | None) -> None:
        if self._pair_token is None:
            raise TVError("Start pairing first")
        data = await self._reachable_req("PUT", "/pairing/pair", {
            "DEVICE_ID": self.ctx.store.client_id, "CHALLENGE_TYPE": int(self._challenge),
            "RESPONSE_VALUE": str(code or "").strip(), "PAIRING_REQ_TOKEN": int(self._pair_token),
        }, auth=False)
        token = _ci(_ci(data, "ITEM"), "AUTH_TOKEN")
        if not token:
            raise TVError("Pairing failed. Check the PIN and try again.")
        self._pair_token = None
        self.save_creds(token=token)
        self.set_status("ready")

    async def _item(self, path: str) -> dict[str, Any]:
        items = _ci(await self._req("GET", path), "ITEMS") or [{}]
        return items[0] if isinstance(items[0], dict) else {}

    async def _item_value(self, path: str) -> Any:
        return _ci(await self._item(path), "VALUE")

    # ----- state ---------------------------------------------------------
    async def poll(self) -> None:
        if not self.is_paired():
            return
        try:
            power = await self._item_value("/state/device/power_mode")
        except Offline:
            # Vizio TVs on Wi-Fi miss the odd request; only call them offline after a few in a row.
            self._poll_failures += 1
            if self._poll_failures >= self.OFFLINE_AFTER or self.status != "ready":
                self.set_status("offline", "Not reachable")
                raise
            return
        self._poll_failures = 0
        self.state["power"] = "on" if str(power) == "1" else "standby"
        if self.state["power"] == "on":
            try:
                self.state["volume"] = await self._item_value(f"{SETTINGS_ROOT}/audio/volume")
                self.state["volume_max"] = 100
                self.state["muted"] = str(await self._item_value(f"{SETTINGS_ROOT}/audio/mute")).lower() == "on"
                current = await self._item_value(f"{SETTINGS_ROOT}/devices/current_input")
                await self._poll_app()
                timer = await self._item_value(f"{SETTINGS_ROOT}/system/sleep_timer")
                # The TV reports the length that was picked, not the time left.
                self.state["sleep_timer"] = str(timer) if timer and str(timer).lower() != "off" else None
                # On the home screen and in apps the TV reports no input: show the app instead.
                self.state["input"] = current or None
            except TVError:
                pass
            if time.monotonic() - self._info_at > INFO_EVERY:
                await self._poll_details()
        else:
            for field in ("app", "app_id", "sleep_timer"):
                self.state.pop(field, None)
        self.set_status("ready")

    async def _poll_app(self) -> None:
        data = await self._req("GET", "/app/current")
        value = _ci(_ci(data, "ITEM"), "VALUE")
        if not isinstance(value, dict):
            self.state.pop("app", None)
            self.state.pop("app_id", None)
            return
        key = _app_key(_ci(value, "NAME_SPACE"), _ci(value, "APP_ID"))
        for app_id, name, ns, vid, _msg in APPS:
            if _app_key(ns, vid) == key:
                self.state["app"], self.state["app_id"] = name, app_id
                return
        self.state["app"], self.state["app_id"] = "Another app", None

    async def _poll_details(self) -> None:
        self._info_at = time.monotonic()
        pages: dict[str, list[dict[str, Any]]] = {}
        details: list[list[str]] = []
        for path, cname, label in DETAILS:
            try:
                if path not in pages:
                    pages[path] = _ci(await self._req("GET", f"{SETTINGS_ROOT}/{path}"), "ITEMS") or []
            except TVError:
                pages[path] = []
            item = next((i for i in pages[path] if str(_ci(i, "CNAME")) == cname), None)
            value = _ci(item, "VALUE")
            if value in (None, "", "N/A"):
                continue
            if cname == "wifi_signal_strength":
                value = f"{value} of 100"
            details.append([label, str(value)])
        if details:
            self.state["details"] = details

    # ----- commands ------------------------------------------------------
    async def send_key(self, key: str) -> None:
        code = self.KEYMAP.get(key)
        if code is None:
            raise TVError(f"Vizio has no {key} button")
        body = {"KEYLIST": [{"CODESET": code[0], "CODE": code[1], "ACTION": "KEYPRESS"}]}
        try:
            await self._reachable_req("PUT", "/key_command/", body)
        except TVError as err:
            if "ignored that" not in str(err):
                raise
            await asyncio.sleep(self.BLOCKED_RETRY_DELAY)
            await self._reachable_req("PUT", "/key_command/", body)

    async def _modify(self, path: str, value: Any) -> None:
        item = await self._item(path)
        await self._reachable_req("PUT", path, {"REQUEST": "MODIFY", "VALUE": value,
                                                "HASHVAL": _ci(item, "HASHVAL")})

    async def set_volume(self, level: int) -> None:
        level = max(0, min(100, int(level)))
        await self._modify(f"{SETTINGS_ROOT}/audio/volume", level)
        self.state["volume"] = level

    async def set_mute(self, mute: bool | None) -> None:
        # The MUTE key toggles, and the polled state can be a few seconds old, so set it directly.
        if mute is None:
            item = await self._item(f"{SETTINGS_ROOT}/audio/mute")
            mute = str(_ci(item, "VALUE")).lower() != "on"
        await self._modify(f"{SETTINGS_ROOT}/audio/mute", "On" if mute else "Off")
        self.state["muted"] = bool(mute)

    async def get_inputs(self) -> list[dict[str, Any]]:
        items = _ci(await self._reachable_req("GET", f"{SETTINGS_ROOT}/devices/name_input"), "ITEMS") or []
        return [{"id": _ci(i, "NAME"), "name": _ci(i, "VALUE") or _ci(i, "NAME")} for i in items if _ci(i, "NAME")]

    async def set_input(self, input_id: str) -> None:
        await self._modify(f"{SETTINGS_ROOT}/devices/current_input", input_id)

    async def get_apps(self) -> list[dict[str, Any]]:
        return [{"id": app_id, "name": name} for app_id, name, *_ in APPS]

    async def launch_app(self, app_id: str) -> None:
        app = next((a for a in APPS if a[0] == app_id), None)
        if app is None:
            raise TVError("That app isn't available on this Vizio TV")
        _id, name, ns, vid, msg = app
        before = await self._current_app_key()
        body = {"VALUE": {"NAME_SPACE": ns, "APP_ID": vid, "MESSAGE": msg}}
        await self._reachable_req("PUT", "/app/launch", body)
        self.state["app"], self.state["app_id"] = name, app_id
        if self._launch_check:
            self._launch_check.cancel()
        target = _app_key(ns, vid)
        if before != target:
            self._launch_check = asyncio.create_task(self._confirm_launch(body, before, target))

    async def _current_app_key(self) -> tuple[int, str] | None:
        try:
            value = _ci(_ci(await self._req("GET", "/app/current"), "ITEM"), "VALUE")
        except TVError:
            return None
        return _app_key(_ci(value, "NAME_SPACE"), _ci(value, "APP_ID")) if isinstance(value, dict) else None

    async def _confirm_launch(self, body: dict[str, Any], before: Any, target: tuple[int, str]) -> None:
        """Resend a launch the TV accepted but ignored, as long as nothing else changed the screen."""
        for _ in range(self.LAUNCH_RETRIES):
            await asyncio.sleep(self.LAUNCH_CHECK_DELAY)
            now = await self._current_app_key()
            if now == target or now != before:
                return
            log.info("%s: the app didn't open, sending the launch again", self.label)
            try:
                await self._req("PUT", "/app/launch", body)
            except TVError:
                return

    async def close(self) -> None:
        if self._launch_check:
            self._launch_check.cancel()
        await super().close()

    # ----- settings ------------------------------------------------------
    async def _static_items(self, parent: str) -> dict[str, Any]:
        """Option lists and ranges for a settings page (they don't change, so read once)."""
        if parent not in self._static:
            try:
                items = _ci(await self._req("GET", f"{STATIC_ROOT}/{parent}"), "ITEMS") or []
            except TVError:
                return {}
            self._static[parent] = {str(_ci(i, "CNAME")): i for i in items if isinstance(i, dict)}
        return self._static[parent]

    async def get_status(self) -> list[dict[str, Any]]:
        """Every readable value on the TV's own status and settings pages, grouped."""
        groups: dict[str, list[list[str]]] = {}
        pages: dict[str, list[Any]] = {}
        for title, page, skip in STATUS_PAGES:
            if page not in pages:
                try:
                    pages[page] = _ci(await self._req("GET", f"{SETTINGS_ROOT}/{page}"), "ITEMS") or []
                except (PairingRequired, Offline):
                    if not pages:
                        raise
                    break  # the TV went away part-way: show what was read
                except TVError:
                    pages[page] = []  # this firmware has no such page
            items = pages[page]
            rows = groups.setdefault(title, [])
            for item in items:
                row = _status_row(item, skip)
                if row and row not in rows:
                    rows.append(row)
        return [{"title": t, "items": rows} for t, rows in groups.items() if rows]

    async def get_settings(self) -> list[dict[str, Any]]:
        pages: dict[str, dict[str, Any]] = {}
        out = []
        for sid, group, path in SETTINGS:
            parent, _, cname = path.rpartition("/")
            if parent not in pages:
                try:
                    items = _ci(await self._reachable_req("GET", f"{SETTINGS_ROOT}/{parent}"), "ITEMS") or []
                except (PairingRequired, Offline):
                    raise
                except TVError:
                    items = []
                pages[parent] = {str(_ci(i, "CNAME")): i for i in items if isinstance(i, dict)}
            item = pages[parent].get(cname)
            if item is None or str(_ci(item, "HIDDEN")).upper() == "TRUE":
                continue
            static = (await self._static_items(parent)).get(cname) or {}
            kind_raw = str(_ci(item, "TYPE") or "")
            entry: dict[str, Any] = {"id": sid, "group": group,
                                     "label": SETTING_LABELS.get(sid) or _ci(item, "NAME") or sid,
                                     "help": SETTING_HELP.get(sid)}
            if kind_raw.startswith("T_ACTION"):
                entry["kind"] = "action"
            elif kind_raw.startswith("T_LIST"):
                options = _ci(item, "ELEMENTS") or _ci(static, "ELEMENTS") or []
                entry.update(kind="choice", value=_ci(item, "VALUE"), options=[str(o) for o in options])
                if not options:
                    continue
            elif kind_raw.startswith("T_VALUE"):
                entry.update(kind="range", value=_ci(item, "VALUE"),
                             min=_ci(static, "MINIMUM") if _ci(static, "MINIMUM") is not None else 0,
                             max=_ci(static, "MAXIMUM") if _ci(static, "MAXIMUM") is not None else 100,
                             step=_ci(static, "INCREMENT") or 1)
            else:
                continue
            out.append(entry)
        return out

    async def set_setting(self, setting_id: str, value: Any) -> None:
        found = next((s for s in SETTINGS if s[0] == setting_id), None)
        if found is None:
            raise TVError("That setting isn't available on this Vizio TV")
        path = f"{SETTINGS_ROOT}/{found[2]}"
        if setting_id == "sleep_timer":
            self.state["sleep_timer"] = str(value) if value and str(value).lower() != "off" else None
        item = await self._item(path)
        kind = str(_ci(item, "TYPE") or "")
        if kind.startswith("T_ACTION"):
            await self._reachable_req("PUT", path, {"REQUEST": "ACTION", "VALUE": "T_ACTION_V1",
                                                    "HASHVAL": _ci(item, "HASHVAL")})
            return
        if kind.startswith("T_VALUE"):
            try:
                value = int(value)
            except (TypeError, ValueError) as err:
                raise TVError("Pick a number for that setting") from err
        else:
            value = str(value)
        await self._reachable_req("PUT", path, {"REQUEST": "MODIFY", "VALUE": value,
                                                "HASHVAL": _ci(item, "HASHVAL")})

