"""Run the web page against simulated TVs. Nothing here talks to a real TV.

    python tests/demo.py              # then open http://127.0.0.1:8799/
    python tests/demo.py --port 9000

For trying changes to the page and taking screenshots. The TVs live in memory and the data folder is
a temporary one, so the real hub and its pairings are never touched. "Find TVs" adds one more
simulated TV; Speak makes no sound; the admin panel's network scan shows a made-up scan.

    python tests/demo.py --plex-from %USERPROFILE%\\TVCommander\\data

borrows the Plex sign-in from that folder (plex.json, or the old box.json) so the Plex section shows a
real library. Browsing only reads it; "Play" goes to the simulated TVs, never to a real one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TVCOMMANDER_HOME"] = tempfile.mkdtemp(prefix="tvc-demo-")

from tvcommander import admin as admin_mod, discovery, manager as manager_mod, netscan, plex as plex_mod, tts  # noqa: E402
from tvcommander.config import Store, config_dir  # noqa: E402
from tvcommander.drivers import DRIVERS, TVError, base  # noqa: E402
from tvcommander.drivers.cast import CastDriver  # noqa: E402
from tvcommander.drivers.dlna import DLNADriver  # noqa: E402
from tvcommander.drivers.playstation import PlayStationDriver  # noqa: E402
from tvcommander.drivers.roku import RokuDriver  # noqa: E402
from tvcommander.drivers.samsung import SamsungDriver  # noqa: E402
from tvcommander.drivers.vizio import APPS as VIZIO_APPS  # noqa: E402
from tvcommander.drivers.vizio import VizioDriver  # noqa: E402
from tvcommander.drivers.webos import WebOSDriver  # noqa: E402
from tvcommander.manager import Manager  # noqa: E402
from tvcommander.server import serve  # noqa: E402

LG_APPS = ["Netflix", "YouTube", "Prime Video", "Disney+", "Apple TV", "Hulu", "HBO Max", "Peacock", "Plex",
           "Pluto TV", "Sling TV", "Spotify - Music and Podcasts", "Tubi: Free Movies & TV", "Live TV",
           "PlayStation 5", "LG Channels", "Web Browser", "Media Player", "Home Hub", "Sports"]
ROKU_APPS = ["Netflix", "YouTube", "The Roku Channel", "Disney+", "Prime Video", "Hulu", "Max", "PBS Kids"]
SCREEN_SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 540"><defs><linearGradient id="g" x2="1" y2="1">'
              b'<stop stop-color="#1d3557"/><stop offset="1" stop-color="#0b132b"/></linearGradient></defs>'
              b'<rect width="960" height="540" fill="url(#g)"/><text x="480" y="280" fill="#e8ecf3" font-size="34" '
              b'font-family="sans-serif" text-anchor="middle">Simulated TV picture</text></svg>')


class Sim(base.Driver):
    """A connection that lives in memory. Subclasses borrow a real driver's name, caps and keys;
    the record's protocol entry may carry "sim": the starting state, or {"offline": true}."""

    real: type[base.Driver] = base.Driver
    apps: list[str] = []
    inputs: list[tuple[str, str, bool | None]] = []

    def __init_subclass__(cls) -> None:
        for attr in ("key", "label", "pairing", "pairing_help", "setup_help", "caps", "KEYMAP"):
            setattr(cls, attr, getattr(cls.real, attr))

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.sim: dict[str, Any] = dict(self.info.get("sim") or {})
        self.offline = bool(self.sim.pop("offline", False))
        self.settings: dict[str, Any] = {"sleep_timer": "Off", "auto_power_off": "10 minutes", "picture_mode": "Standard",
                                         "backlight": 62, "dialogue_enhancer": "Off", "volume_leveling": "On",
                                         "surround_sound": "Off", "closed_captions": "Off"}

    async def poll(self) -> None:
        if self.offline:
            self.state = {}
            self.set_status("offline", "Not reachable")
            return
        if not self.is_paired():
            return
        for field, value in self.sim.items():
            self.state.setdefault(field, value)
        self.set_status("ready")

    def _need_on(self) -> None:
        if self.offline:
            raise base.Offline(f"The {self.label} TV is not reachable")

    # ----- pairing -------------------------------------------------------
    async def pair_start(self) -> dict[str, Any]:
        self._need_on()
        if self.pairing == "prompt":
            await asyncio.sleep(2.0)  # "choose Allow on the TV"
            self.save_creds(demo=True)
            self.set_status("ready")
            return {"done": True}
        return {"needs_code": True, "message": "Enter the PIN shown on the TV (any code but 0000 works here)"}

    async def pair_finish(self, code: str | None) -> None:
        await asyncio.sleep(0.6)
        if not code or str(code).strip() == "0000":
            raise TVError("Pairing failed. Check the PIN and try again.")
        self.save_creds(demo=True)
        self.set_status("ready")

    # ----- commands ------------------------------------------------------
    async def send_key(self, key: str) -> None:
        self._need_on()
        await asyncio.sleep(0.04)
        if key not in self.KEYMAP:
            raise TVError(f"{self.label} has no {key} button")
        s = self.state
        if key in ("VOL_UP", "VOL_DOWN") and s.get("volume") is not None:
            s["volume"] = max(0, min(100, s["volume"] + (1 if key == "VOL_UP" else -1)))
        elif key == "MUTE":
            s["muted"] = not s.get("muted")
        elif key in ("POWER", "POWER_ON", "POWER_OFF"):
            on = key == "POWER_ON" or (key == "POWER" and s.get("power") != "on")
            s["power"] = "on" if on else "standby"
        elif key == "HOME":
            s.update(app=None, app_id=None, media=None)
        self.changed()

    async def set_volume(self, level: int) -> None:
        self._need_on()
        self.state["volume"] = max(0, min(100, int(level)))
        self.changed()

    async def get_apps(self) -> list[dict[str, Any]]:
        self._need_on()
        await asyncio.sleep(0.3)
        return [{"id": name.lower().replace(" ", "-"), "name": name} for name in self.apps]

    async def launch_app(self, app_id: str) -> None:
        self._need_on()
        name = next((n for n in self.apps if n.lower().replace(" ", "-") == app_id), None)
        if name is None:
            raise TVError("That app isn't available on this TV")
        self.state.update(power="on", app=name, app_id=app_id, media=None, input=None)
        self.changed()

    async def get_inputs(self) -> list[dict[str, Any]]:
        self._need_on()
        await asyncio.sleep(0.2)
        return [{"id": i, "name": n, "connected": c} for i, n, c in self.inputs]

    async def set_input(self, input_id: str) -> None:
        self._need_on()
        name = next((n for i, n, _ in self.inputs if i == input_id), input_id)
        self.state.update(input=input_id, app=name, app_id=None, media=None)
        self.changed()

    async def send_text(self, text: str) -> None:
        self._need_on()

    async def notify(self, message: str) -> None:
        self._need_on()

    async def play_audio(self, url: str, title: str) -> None:
        self._need_on()
        await asyncio.sleep(0.5)

    async def play_video(self, url: str, content_type: str, title: str, subtitle: str | None = None,
                         image: str | None = None) -> None:
        self._need_on()
        await asyncio.sleep(0.8)
        self.state["app"] = "Plex"
        self.state["media"] = {"app": "Plex", "title": title, "subtitle": subtitle,
                               "image": image, "state": "playing", "position": 0, "duration": None,
                               "stream": url}  # what a real TV would fetch, for checking the stream by hand
        self.changed()

    async def screenshot(self) -> tuple[bytes, str]:
        self._need_on()
        if self.state.get("power") != "on":
            raise TVError("Turn the TV on to see its screen")
        return SCREEN_SVG, "image/svg+xml"

    async def get_settings(self) -> list[dict[str, Any]]:
        self._need_on()
        await asyncio.sleep(0.3)
        if self.state.get("power") != "on":
            raise TVError("The TV is in standby")
        v = self.settings
        return [
            {"id": "sleep_timer", "group": "Timers & power", "label": "Sleep timer", "help": None, "kind": "choice",
             "value": v["sleep_timer"], "options": ["Off", "30 minutes", "60 minutes", "90 minutes", "120 minutes"]},
            {"id": "auto_power_off", "group": "Timers & power", "label": "Auto power off", "kind": "choice",
             "help": "Turns the TV off after 10 minutes with no signal, for example on an empty HDMI input.",
             "value": v["auto_power_off"], "options": ["Off", "10 minutes"]},
            {"id": "blank_screen", "group": "Timers & power", "label": "Blank screen (sound only)", "kind": "action",
             "help": "Turns the picture off and keeps the sound. Press any button to bring it back."},
            {"id": "picture_mode", "group": "Picture", "label": "Picture mode", "help": None, "kind": "choice",
             "value": v["picture_mode"], "options": ["Standard", "Calibrated", "Calibrated Dark", "Vivid", "Game"]},
            {"id": "backlight", "group": "Picture", "label": "Brightness", "help": None, "kind": "range",
             "value": v["backlight"], "min": 0, "max": 100, "step": 1},
            {"id": "dialogue_enhancer", "group": "Sound", "label": "ClearDialog", "help": None, "kind": "choice",
             "value": v["dialogue_enhancer"], "options": ["Off", "On"]},
            {"id": "volume_leveling", "group": "Sound", "label": "Volume leveling", "help": None, "kind": "choice",
             "value": v["volume_leveling"], "options": ["Off", "On"]},
            {"id": "closed_captions", "group": "Captions", "label": "Closed captions", "help": None, "kind": "choice",
             "value": v["closed_captions"], "options": ["Off", "On"]},
        ]

    async def get_status(self) -> list[dict[str, Any]]:
        self._need_on()
        await asyncio.sleep(0.3)
        if self.state.get("power") != "on":
            raise TVError("The TV is in standby")
        v = self.settings
        return [
            {"title": "Signal", "items": [["Resolution", "1080p"], ["Frame Rate", "60"], ["Audio In", "Dolby Digital"]]},
            {"title": "Picture", "items": [["Picture Mode", str(v["picture_mode"])], ["Brightness", str(v["backlight"])]]},
            {"title": "Network", "items": [["Connection", "WiFi 5GHz"], ["Wi-Fi signal", "62 of 100"]]},
            {"title": "Power and timers", "items": [["Sleep Timer", str(v["sleep_timer"])],
                                                    ["Auto Power Off", str(v["auto_power_off"])]]},
        ]

    async def set_setting(self, setting_id: str, value: Any) -> None:
        self._need_on()
        if setting_id in self.settings and value is not None:
            self.settings[setting_id] = value
        if setting_id == "sleep_timer":
            self.state["sleep_timer"] = None if str(value).lower() == "off" else str(value)
        self.changed()


class SimWebOS(Sim):
    real = WebOSDriver
    apps = LG_APPS
    inputs = [("HDMI_1", "PlayStation 5", True), ("HDMI_2", "HDMI 2", False), ("HDMI_3", "Cable box", True),
              ("ANTENNA", "Live TV", None)]


class SimVizio(Sim):
    real = VizioDriver
    apps = [name for _id, name, *_ in VIZIO_APPS]
    inputs = [("hdmi1", "HDMI-1", None), ("hdmi2", "HDMI-2", None), ("comp", "COMP", None), ("tuner", "TV", None)]


class SimRoku(Sim):
    real = RokuDriver
    apps = ROKU_APPS
    inputs = [("tvinput.hdmi1", "HDMI 1", None), ("tvinput.dtv", "Antenna TV", None)]


class SimSamsung(Sim):
    real = SamsungDriver
    apps = ["Netflix", "YouTube", "Samsung TV Plus", "Prime Video"]


class SimCast(Sim):
    real = CastDriver

    def supported_keys(self) -> set[str]:
        return set()

    async def media(self, action: str) -> None:
        media = self.state.get("media")
        if media:
            media["state"] = "paused" if media.get("state") == "playing" else "playing"
            self.changed()


class SimDLNA(Sim):
    real = DLNADriver


class SimPlayStation(Sim):
    real = PlayStationDriver

    def is_paired(self) -> bool:
        return True

    def supports(self, cap: str) -> bool:
        return cap == base.NOW_PLAYING

    def describe(self) -> dict[str, Any]:
        info = super().describe()
        info.update(paired=False, has_account=False, login_url="https://example.invalid/psn-sign-in")
        return info

    async def pair_finish(self, code: str | None) -> None:
        await asyncio.sleep(1.0)
        raise TVError("This is a simulated console, so it can't be linked.")


def tv(device_id: str, name: str, brand: str, model: str, host: str, mac: str | None,
       protocols: dict[str, dict[str, Any]], paired: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"id": device_id, "name": name, "custom_name": None, "brand": brand, "model": model, "host": host,
            "mac": mac, "ids": [], "added": time.time() - 86400,
            "protocols": {k: {"sim": v} for k, v in protocols.items()},
            "credentials": {k: {"demo": True} for k in paired}}


MEDIA = {"app": "YouTube", "title": "Bluey: The Sign (full episode)", "subtitle": "Bluey - Official Channel",
         "state": "playing"}
TVS = [
    tv("tv-living", "Living Room", "LG", "55UA7500ZUA", "192.0.2.65", "64:75:da:00:00:01",
       {"webos": {"power": "on", "app": "PlayStation 5", "app_id": "playstation-5", "input": "HDMI_1", "volume": 22,
                  "volume_max": 100, "muted": False},
        "cast": {}, "dlna": {"offline": True}}, paired=("webos",)),
    tv("tv-playroom", "Playroom", "Vizio", "WHD32M-1031", "192.0.2.31", "2c:64:1f:00:00:02",
       {"vizio": {"power": "on", "app": "YouTube", "app_id": "youtube", "volume": 9, "volume_max": 100,
                  "muted": False, "sleep_timer": "30 minutes",
                  "details": [["Software", "ViziOS 1.8"], ["Connection", "WiFi 5GHz"], ["Wi-Fi signal", "62 of 100"]]},
        "cast": {"media": MEDIA}}, paired=("vizio",)),
    tv("tv-guest", "Guest Bedroom", "Vizio", "WHD32M-1030", "192.0.2.64", "2c:64:1f:00:00:03",
       {"vizio": {"power": "standby"}, "cast": {}}, paired=("vizio",)),
    tv("tv-den", "Den", "Samsung", "QN55Q60", "192.0.2.80", None,
       {"samsung": {"power": "on"}, "dlna": {"power": "on", "volume": 14, "volume_max": 100, "muted": True}}),
    tv("tv-garage", "Garage", "Roku", "TCL 43S435", "192.0.2.90", "d8:31:34:00:00:05",
       {"roku": {"offline": True}}),
    tv("tv-ps5", "PS5-569", "Sony", "PlayStation 5", "192.0.2.119", None,
       {"playstation": {"power": "on", "app": "Astro Bot"}}),
]
NEW_TV = {"host": "192.0.2.77", "name": "Kitchen", "brand": "Roku", "model": "Roku Express", "mac": "d8:31:34:00:00:07",
          "ids": ["uuid:demo-kitchen"],
          "protocols": {"roku": {"sim": {"power": "on", "app": "The Roku Channel", "volume": None}}}}


def fake_scan() -> dict[str, Any]:
    def host(ip: str, label: str, kind: str, name: str, ports: list[int], **extra: Any) -> dict[str, Any]:
        return {"ip": ip, "mac": extra.pop("mac", "5c:53:c3:00:00:" + ip.rsplit(".", 1)[1][-2:].zfill(2)),
                "ports": ports, "port_names": {str(p): n for p, n in ((80, "Web page"), (443, "Secure web page"),
                                               (23, "Telnet"), (8009, "Google Cast"), (3000, "LG webOS"))},
                "latency_ms": 3.4, "hostname": name, "name": name, "services": [], "manufacturer": extra.pop("maker", ""),
                "model": "", "private_mac": False, "kind": kind, "label": label, "known_tv_id": None,
                "can_add_tv": False, "notes": [], "new": False, **extra}

    hosts = [
        host("192.0.2.1", "Router (gateway)", "router", "Gateway", [53, 80, 443]),
        host("192.0.2.65", "TV (added)", "tv", "Living Room", [3000, 8009], known_tv_id="tv-living", maker="LG"),
        host("192.0.2.31", "TV (added)", "tv", "Playroom", [7345, 8009], known_tv_id="tv-playroom", maker="Vizio"),
        host("192.0.2.77", "Possible TV", "tv_candidate", "Kitchen", [8060], can_add_tv=True, new=True, maker="Roku"),
        host("192.0.2.140", "Camera", "camera", "Porch camera", [23, 80], new=True,
             notes=[{"severity": "high", "title": "Telnet is open"}]),
        host("192.0.2.20", "Phone / tablet / watch", "phone", "", [], private_mac=True, mac="a2:11:22:33:44:55"),
    ]
    return {"id": time.strftime("%Y%m%d-%H%M%S"), "started": time.time() - 600, "duration_s": 11.2,
            "network": "192.0.2.0/24", "interface": "Ethernet", "gateway": "192.0.2.1", "hosts": hosts, "gone": [],
            "findings": [{"severity": "high", "title": "Telnet is open", "host": "192.0.2.140", "device": "Porch camera",
                          "detail": "Telnet sends passwords in plain text. Turn it off in the device's settings."},
                         {"severity": "medium", "title": "UPnP is on in the router", "host": "192.0.2.1",
                          "device": "Gateway", "detail": "Apps and devices can open ports to the internet without asking."}],
            "summary": {"devices": len(hosts), "kinds": {"router": 1, "tv": 2, "tv_candidate": 1, "camera": 1, "phone": 1},
                        "new": 2, "gone": 0, "high": 1, "medium": 1}}


async def main() -> None:
    parser = argparse.ArgumentParser(description="TV Commander with simulated TVs")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--plex-from", help="folder with a Plex sign-in (plex.json or box.json) to borrow")
    args = parser.parse_args()
    if args.plex_from:
        import shutil
        for name in ("plex.json", "box.json"):
            if (Path(args.plex_from) / name).exists():
                shutil.copy(Path(args.plex_from) / name, config_dir() / name)
                break

    for sim in (SimWebOS, SimVizio, SimRoku, SimSamsung, SimCast, SimDLNA, SimPlayStation):
        DRIVERS[sim.key] = sim

    async def scan(_session: Any, timeout: float = 3.5, host: str | None = None) -> list[dict[str, Any]]:
        await asyncio.sleep(2.5 if host is None else 1.0)
        if host not in (None, NEW_TV["host"]):
            return []
        return [json.loads(json.dumps(NEW_TV))]

    async def no(*_a: Any, **_kw: Any) -> Any:
        return None

    async def closed(*_a: Any, **_kw: Any) -> bool:
        return False

    async def router_answers(*_a: Any, **_kw: Any) -> float:
        return 1.6

    async def speak(_session: Any, text: str, voice: str | None = None) -> bytes:
        if not " ".join(text.split()):
            raise TVError("Type something to say")
        await asyncio.sleep(0.8)
        return b"demo"

    discovery.scan = scan
    manager_mod.tcp_open = closed
    manager_mod.wake_on_lan = manager_mod.lookup_mac = no
    netscan.network_info = lambda: {"hostname": "Desktop", "gateway": "192.0.2.1", "primary_ip": "192.0.2.10",
                                    "interfaces": [{"name": "Ethernet", "ip": "192.0.2.10", "prefix": 24,
                                                    "network": "192.0.2.0/24"}]}
    admin_mod.tcp_check = router_answers
    tts.synthesize = speak

    # The Plex app on the simulated living-room TV. Never ask plex.tv: the real account's players
    # are real TVs.
    async def players(_self: Any) -> list[dict[str, Any]]:
        return [{"id": "demo-plex-lg", "name": "LG 55UA7500ZUA", "product": "Plex for LG", "address": None}]

    async def play_in_app(_self: Any, player: dict[str, Any], key: str, offset_ms: int) -> None:
        await asyncio.sleep(1.0)

    plex_mod.Plex.players = players
    plex_mod.Plex.play_in_app = play_in_app

    scans = config_dir() / "scans"
    scans.mkdir(exist_ok=True)
    scan_doc = fake_scan()
    (scans / f"scan-{scan_doc['id']}.json").write_text(json.dumps(scan_doc), encoding="utf-8")

    store = Store()
    store.devices.update({rec["id"]: rec for rec in TVS})
    print(f"TV Commander demo with {len(TVS)} simulated TVs: http://127.0.0.1:{args.port}/")
    await serve(Manager(store), "127.0.0.1", args.port, lan=False)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
