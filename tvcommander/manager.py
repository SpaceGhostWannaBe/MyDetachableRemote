"""Keeps the list of TVs, routes each command to the best protocol, and broadcasts state."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import time
from typing import Any, Awaitable, Callable

import aiohttp

from . import discovery
from .config import Store
from .drivers import CAP_PRIORITY, DRIVERS, PRIORITY, Context, Driver, TVError, friendly_error
from .drivers import base as caps
from .netutil import lookup_mac, normalize_mac, tcp_open, wake_on_lan

log = logging.getLogger(__name__)

# Which capability each high-level action needs.
ACTION_CAPS = {
    "volume_step": caps.VOLUME, "volume_set": caps.VOLUME_SET, "mute": caps.MUTE,
    "channel": caps.CHANNEL, "media": caps.MEDIA, "launch": caps.APPS, "apps": caps.APPS,
    "input": caps.INPUTS, "inputs": caps.INPUTS, "text": caps.TEXT, "notify": caps.NOTIFY,
    "setting": caps.SETTINGS, "settings": caps.SETTINGS,
}
KEY_ACTIONS = {
    "VOL_UP": ("volume_step", True), "VOL_DOWN": ("volume_step", False), "MUTE": ("mute", None),
    "CH_UP": ("channel", True), "CH_DOWN": ("channel", False),
    "POWER": ("power", None), "POWER_ON": ("power", True), "POWER_OFF": ("power", False),
    **{a: ("media", a) for a in caps.MEDIA_ACTIONS},
}


class TV:
    """One physical TV and the protocol drivers that can reach it."""

    def __init__(self, record: dict[str, Any], ctx: Context) -> None:
        self.rec = record
        self.ctx = ctx
        self.drivers: dict[str, Driver] = {}
        self.reachable: bool | None = None
        self.last_seen: float | None = None
        self.online_since: float | None = None
        self.went_offline = 0
        self._cast_checked = 0.0
        # Command statistics for the admin panel, overall and per connection.
        self.stats: dict[str, Any] = {"ok": 0, "failed": 0, "total_ms": 0.0, "last_error": None,
                                      "last_ok": None, "per_driver": {}}
        self.sync_drivers()

    @property
    def id(self) -> str:
        return self.rec["id"]

    @property
    def is_console(self) -> bool:
        return "playstation" in self.rec.get("protocols", {})

    @property
    def label(self) -> str:
        return self.rec.get("custom_name") or self.rec.get("name") or self.rec.get("host") or self.id

    def sync_drivers(self) -> None:
        for key, info in self.rec.get("protocols", {}).items():
            if key in DRIVERS and key not in self.drivers and not info.get("disabled"):
                self.drivers[key] = DRIVERS[key](self.rec, self.ctx)

    def candidates(self, cap: str, key: str | None = None) -> list[Driver]:
        order = CAP_PRIORITY.get(cap, PRIORITY)
        order = order + [k for k in PRIORITY if k not in order]
        out = []
        for k in order:
            d = self.drivers.get(k)
            if d is None or not d.supports(cap) or not d.is_paired():
                continue
            if key is not None and key not in d.supported_keys():
                continue
            out.append(d)
        return out

    async def run(self, cap: str, fn: Callable[[Driver], Awaitable[Any]], key: str | None = None) -> Any:
        drivers = self.candidates(cap, key)
        if not drivers:
            pending = [d for d in self.drivers.values() if d.supports(cap) and not d.is_paired()
                       and (key is None or key in d.supported_keys())]
            if pending:
                raise TVError(f"Pair {pending[0].label} first (open the TV's Connections panel)")
            raise TVError("This TV doesn't support that")
        what = f"{cap} {key}" if key else cap
        errors: list[str] = []
        started = time.perf_counter()
        for d in drivers:
            attempt = time.perf_counter()
            try:
                result = await fn(d)
                self._record(d.key, True, attempt)
                self._record(None, True, started)
                log.debug("%s: %s via %s ok", self.label, what, d.key)
                if errors:
                    log.info("%s: %s worked via %s after another connection failed", self.label, what, d.key)
                self.ctx.changed(self.id)
                return result
            except TVError as err:
                self._record(d.key, False, attempt, str(err), what)
                log.info("%s: %s via %s failed: %s", self.label, what, d.key, err)
                errors.append(str(err))
            except Exception as err:  # noqa: BLE001 - keep trying other protocols
                self._record(d.key, False, attempt, friendly_error(err), what)
                log.exception("%s: %s via %s crashed", self.label, what, d.key)
                errors.append(friendly_error(err))
        self._record(None, False, started, errors[0] if errors else "Command failed", what)
        log.warning("%s: %s failed on every connection: %s", self.label, what, "; ".join(errors))
        raise TVError(errors[0] if errors else "Command failed")

    def _record(self, driver: str | None, ok: bool, started: float, error: str | None = None,
                what: str | None = None) -> None:
        bucket = self.stats if driver is None else self.stats["per_driver"].setdefault(
            driver, {"ok": 0, "failed": 0, "total_ms": 0.0, "last_error": None, "last_ok": None})
        if ok:
            bucket["ok"] += 1
            bucket["total_ms"] += (time.perf_counter() - started) * 1000
            bucket["last_ok"] = time.time()
        else:
            bucket["failed"] += 1
            bucket["last_error"] = {"time": time.time(), "what": what, "message": error}

    def health(self) -> dict[str, Any]:
        """Connection and command details for the admin panel (never includes pairing keys)."""
        def summary(b: dict[str, Any]) -> dict[str, Any]:
            total = b["ok"] + b["failed"]
            return {"ok": b["ok"], "failed": b["failed"],
                    "success_pct": round(100 * b["ok"] / total) if total else None,
                    "avg_ms": round(b["total_ms"] / b["ok"], 1) if b["ok"] else None,
                    "last_ok": b["last_ok"], "last_error": b["last_error"]}

        conns = []
        for k in PRIORITY:
            d = self.drivers.get(k)
            if d is None:
                continue
            info = d.describe()
            info["port"] = (self.rec.get("protocols", {}).get(k) or {}).get("port")
            info["stats"] = summary(self.stats["per_driver"].get(
                k, {"ok": 0, "failed": 0, "total_ms": 0.0, "last_error": None, "last_ok": None}))
            conns.append(info)
        return {
            "id": self.id, "name": self.label, "brand": self.rec.get("brand"), "model": self.rec.get("model"),
            "host": self.rec.get("host"), "mac": self.rec.get("mac"), "added": self.rec.get("added"),
            "reachable": self.reachable, "last_seen": self.last_seen, "online_since": self.online_since,
            "went_offline": self.went_offline, "power": self.power_state(),
            "commands": summary(self.stats), "connections": conns,
        }

    # ---------------------------------------------------------------- actions
    async def power(self, on: bool | None) -> str | None:
        if on is None:
            on = self.power_state() not in ("on",)
        woke = False
        log.info("%s: power %s requested", self.label, "on" if on else "off")
        if on and self.rec.get("mac") and not self.is_console:
            await wake_on_lan(self.rec["mac"], self.rec["host"])
            log.info("%s: Wake-on-LAN sent to %s", self.label, self.rec["mac"])
            woke = True
        try:
            await self.run(caps.POWER_ON if on else caps.POWER_OFF, lambda d: d.power(on))
        except TVError:
            if woke:
                return "Wake-on-LAN signal sent"
            if on:
                raise TVError("The TV is unreachable. Set its MAC address (Info tab) so it can be "
                              "woken over the network.")
            raise
        return None

    async def key(self, key: str) -> None:
        if key in KEY_ACTIONS:
            action, value = KEY_ACTIONS[key]
            return await self.do(action, value)
        await self.run(caps.KEYS, lambda d: d.send_key(key), key=key)

    async def do(self, action: str, value: Any = None) -> Any:
        if action == "key":
            return await self.key(str(value))
        if action == "power":
            return await self.power(value)
        if action == "volume_step":
            return await self.run(caps.VOLUME, lambda d: d.volume_step(bool(value)))
        if action == "volume_set":
            return await self.run(caps.VOLUME_SET, lambda d: d.set_volume(int(value)))
        if action == "mute":
            return await self.run(caps.MUTE, lambda d: d.set_mute(value))
        if action == "channel":
            return await self.run(caps.CHANNEL, lambda d: d.channel_step(bool(value)))
        if action == "media":
            return await self.run(caps.MEDIA, lambda d: d.media(str(value)))
        if action == "launch":
            return await self.run(caps.APPS, lambda d: d.launch_app(str(value)))
        if action == "input":
            return await self.run(caps.INPUTS, lambda d: d.set_input(str(value)))
        if action == "text":
            return await self.run(caps.TEXT, lambda d: d.send_text(str(value)))
        if action == "notify":
            return await self.run(caps.NOTIFY, lambda d: d.notify(str(value)))
        if action == "setting":
            if not isinstance(value, dict) or not value.get("id"):
                raise TVError("Say which setting to change")
            return await self.run(caps.SETTINGS, lambda d: d.set_setting(str(value["id"]), value.get("value")))
        raise TVError(f"Unknown action {action}")

    async def apps(self) -> dict[str, Any]:
        drivers = self.candidates(caps.APPS)
        if not drivers:
            return {"apps": [], "driver": None}
        d = drivers[0]
        apps = await self.run(caps.APPS, lambda drv: drv.get_apps())
        return {"apps": apps, "driver": d.key}

    async def settings(self) -> list[dict[str, Any]]:
        if not self.candidates(caps.SETTINGS):
            return []
        return await self.run(caps.SETTINGS, lambda d: d.get_settings())

    async def status(self) -> list[dict[str, Any]]:
        """Everything the TV reports about itself, from every connection that has something to say."""
        groups: list[dict[str, Any]] = []
        errors: list[TVError] = []
        for d in self.candidates(caps.STATUS):
            try:
                groups += await d.get_status()
            except TVError as err:
                errors.append(err)
        if not groups and errors:
            raise errors[0]
        return groups

    async def inputs(self) -> list[dict[str, Any]]:
        if not self.candidates(caps.INPUTS):
            return []
        return await self.run(caps.INPUTS, lambda d: d.get_inputs())

    # ---------------------------------------------------------------- state
    async def poll(self) -> None:
        async def one(d: Driver) -> bool:
            try:
                await asyncio.wait_for(d.poll(), 12)
                return d.status == "ready" or bool(d.state)
            except Exception as err:  # noqa: BLE001
                log.debug("poll %s/%s: %s", self.label, d.key, err)
                return False

        results = await asyncio.gather(*(one(d) for d in self.drivers.values()))
        alive = any(results)
        if not alive:
            alive = await tcp_open(self.rec["host"], self._any_port(), 1.0)
        if alive != self.reachable:
            if alive:
                self.online_since = time.time()
            elif self.reachable:
                self.went_offline += 1
                self.online_since = None
            log.info("%s (%s) is %s", self.label, self.rec.get("host"),
                     "reachable" if alive else "not reachable (off or disconnected)")
        self.reachable = alive
        if alive:
            self.last_seen = time.time()
            self._absorb_info()
            await self._maybe_attach_cast()
        self.ctx.changed(self.id)

    async def _maybe_attach_cast(self) -> None:
        """Vizio TVs paired before Cast was detected on them: add Cast once it answers."""
        protos = self.rec.setdefault("protocols", {})
        if "cast" in protos or "vizio" not in protos or time.monotonic() - self._cast_checked < 3600:
            return
        self._cast_checked = time.monotonic()
        if not await tcp_open(self.rec["host"], 8009, 1.0):
            return
        protos["cast"] = await discovery.cast_protocol(self.ctx.session, self.rec["host"])
        log.info("%s: Google Cast found, added as a connection", self.label)
        cast_name = protos["cast"].get("name")
        if cast_name and not self.rec.get("custom_name") and is_generic_name(self.rec.get("name")):
            self.rec["name"] = cast_name
        self.sync_drivers()
        self.ctx.save()

    def _any_port(self) -> int:
        ports = {"roku": 8060, "samsung": 8001, "webos": 3000, "androidtv": 6466, "cast": 8009,
                 "adb": 5555, "vizio": 7345, "sony": 80, "playstation": 9295}
        for k in self.drivers:
            if k in ports:
                return int(self.rec["protocols"][k].get("port", ports[k]))
        return 80

    def _absorb_info(self) -> None:
        """Copy name/model/MAC learned by drivers into the record."""
        changed = False
        for d in self.drivers.values():
            info = d.info
            if not self.rec.get("mac"):
                mac = normalize_mac(info.get("mac")) or next(
                    (normalize_mac(m) for m in (info.get("macs") or {}).values() if normalize_mac(m)), None)
                if mac:
                    self.rec["mac"] = mac
                    changed = True
            if info.get("model") and not self.rec.get("model"):
                self.rec["model"] = info["model"]
                changed = True
        if changed:
            self.ctx.save()

    def power_state(self) -> str:
        if self.reachable is False:
            return "off"
        for k in PRIORITY:
            d = self.drivers.get(k)
            if d and d.is_paired() and d.state.get("power"):
                return d.state["power"]
        for d in self.drivers.values():
            if d.state.get("power"):
                return d.state["power"]
        return "on" if self.reachable else "unknown"

    def merged_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {}
        for k in reversed(CAP_PRIORITY["now_playing"]):  # best source written last
            d = self.drivers.get(k)
            if d is None:
                continue
            for field in ("app", "app_id", "input", "channel", "media", "details", "sleep_timer"):
                if d.state.get(field) is not None:
                    state[field] = d.state[field]
        vol_order = ["webos", "androidtv", "sony", "vizio", "dlna", "cast"]
        for k in vol_order:
            d = self.drivers.get(k)
            if d and d.state.get("volume") is not None and d.is_paired():
                state["volume"] = d.state["volume"]
                state["volume_max"] = d.state.get("volume_max", 100)
                state["muted"] = d.state.get("muted")
                break
        state["power"] = self.power_state()
        return state

    def public(self) -> dict[str, Any]:
        cap_list = sorted({c for d in self.drivers.values() if d.is_paired() for c in d.caps if d.supports(c)})
        keys = sorted({k for d in self.drivers.values() if d.is_paired() and d.supports(caps.KEYS)
                       for k in d.supported_keys()})
        # Wake-on-LAN as a fallback "on" for TVs; PlayStations ignore magic packets.
        if self.rec.get("mac") and caps.POWER_ON not in cap_list and not self.is_console:
            cap_list.append(caps.POWER_ON)
        media_keys: set[str] = set()
        for d in self.drivers.values():
            if not (d.is_paired() and d.supports(caps.MEDIA)):
                continue
            native = d.supported_keys()
            if not native:  # e.g. Cast: handles every media action itself, but only while something plays
                if d.state.get("media"):
                    media_keys |= set(caps.MEDIA_ACTIONS)
                continue
            media_keys |= {a for a in caps.MEDIA_ACTIONS if a in native}
            if {"PLAY", "PAUSE"} <= native:
                media_keys.add("PLAY_PAUSE")
        return {
            "id": self.id,
            "kind": "console" if self.is_console else "tv",
            "name": self.rec.get("custom_name") or self.rec.get("name"),
            "brand": self.rec.get("brand"),
            "model": self.rec.get("model"),
            "host": self.rec.get("host"),
            "mac": self.rec.get("mac"),
            "reachable": self.reachable,
            "last_seen": self.last_seen,
            "state": self.merged_state(),
            "caps": cap_list,
            "keys": keys,
            "media_keys": sorted(media_keys),
            "connections": [self.drivers[k].describe() for k in PRIORITY if k in self.drivers],
        }

    async def close(self) -> None:
        await asyncio.gather(*(d.close() for d in self.drivers.values()), return_exceptions=True)


def is_generic_name(name: str | None) -> bool:
    """A factory name such as "VIZIOTV" that says nothing about which TV it is."""
    return not name or name.replace(" ", "").upper() in {"VIZIOTV", "VIZIO", "SMARTCAST", "TV"}


def make_id(found: dict[str, Any]) -> str:
    basis = found.get("mac") or (found.get("ids") or [None])[0] or found["host"]
    return "tv-" + hashlib.sha1(str(basis).encode()).hexdigest()[:10]


class Manager:
    def __init__(self, store: Store | None = None) -> None:
        self.store = store or Store()
        self.session: aiohttp.ClientSession | None = None
        self.ctx: Context | None = None
        self.tvs: dict[str, TV] = {}
        self.listeners: set[asyncio.Queue] = set()
        self.scanning = False
        self._dirty: set[str] = set()
        self._flush_handle: asyncio.TimerHandle | None = None
        self._poll_task: asyncio.Task | None = None
        self.focus: str | None = None

    async def start(self) -> None:
        self.session = aiohttp.ClientSession()
        self.ctx = Context(self.store, self.session, self._changed, self.store.dir)
        for rec in self.store.devices.values():
            self.tvs[rec["id"]] = TV(rec, self.ctx)
            paired = [k for k, d in self.tvs[rec["id"]].drivers.items() if d.is_paired()]
            log.info("Saved TV: %s at %s, connections %s (paired/usable: %s)", self.tvs[rec["id"]].label,
                     rec.get("host"), sorted(rec.get("protocols", {})), sorted(paired) or "none")
        self._poll_task = asyncio.create_task(self._poll_loop())
        if not self.tvs:
            asyncio.create_task(self.scan())

    async def stop(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
        await asyncio.gather(*(tv.close() for tv in self.tvs.values()), return_exceptions=True)
        if self.session:
            await self.session.close()

    # ---------------------------------------------------------------- events
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self.listeners.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.listeners.discard(q)

    def emit(self, event: dict[str, Any]) -> None:
        for q in list(self.listeners):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def _changed(self, device_id: str) -> None:
        """Coalesce bursts of state changes into one event per device every 150 ms."""
        self._dirty.add(device_id)
        if self._flush_handle is None:
            loop = asyncio.get_running_loop()
            self._flush_handle = loop.call_later(0.15, self._flush)

    def _flush(self) -> None:
        self._flush_handle = None
        dirty, self._dirty = self._dirty, set()
        for device_id in dirty:
            tv = self.tvs.get(device_id)
            if tv:
                self.emit({"type": "device", "device": tv.public()})

    def snapshot(self) -> dict[str, Any]:
        return {"devices": [tv.public() for tv in self.sorted_tvs()], "scanning": self.scanning}

    def sorted_tvs(self) -> list[TV]:
        return sorted(self.tvs.values(), key=lambda t: (str(t.public()["name"]).lower(), t.id))

    def get(self, device_id: str) -> TV:
        tv = self.tvs.get(device_id)
        if tv is None:
            raise TVError("Unknown TV")
        return tv

    # ---------------------------------------------------------------- polling
    async def _poll_loop(self) -> None:
        tick = 0
        while True:
            try:
                due = [tv for tv in self.tvs.values() if tv.id == self.focus or tick % 4 == 0]
                await asyncio.gather(*(tv.poll() for tv in due), return_exceptions=True)
            except Exception:  # noqa: BLE001
                log.exception("poll loop")
            tick += 1
            await asyncio.sleep(4)

    async def refresh(self, device_id: str) -> None:
        await self.get(device_id).poll()

    # ---------------------------------------------------------------- discovery
    async def scan(self, host: str | None = None) -> list[str]:
        if host is None and self.scanning:
            return []
        if host is None:
            self.scanning = True
            self.emit({"type": "scan", "state": "running"})
        try:
            found = await discovery.scan(self.session, host=host)
        finally:
            if host is None:
                self.scanning = False
        ids = [self._merge(dev) for dev in found]
        log.info("Scan%s found %d TV(s)%s", f" of {host}" if host else "", len(found),
                 "".join(f"\n    {d.get('name')} at {d['host']} [{', '.join(sorted(d['protocols']))}]"
                         for d in found))
        self.store.save()
        for device_id in ids:
            asyncio.create_task(self.refresh(device_id))
        if host is None:
            self.emit({"type": "scan", "state": "done", "found": len(ids)})
        self.emit({"type": "devices", **self.snapshot()})
        return ids

    def _find_existing(self, dev: dict[str, Any]) -> dict[str, Any] | None:
        ids = set(dev.get("ids") or [])
        for rec in self.store.devices.values():
            if dev.get("mac") and rec.get("mac") == dev["mac"]:
                return rec
            if ids & set(rec.get("ids") or []):
                return rec
        for rec in self.store.devices.values():
            if rec.get("host") == dev["host"]:
                return rec
        return None

    def _merge(self, dev: dict[str, Any]) -> str:
        rec = self._find_existing(dev)
        if rec is None:
            device_id = make_id(dev)
            while device_id in self.store.devices:
                device_id += "x"
            rec = {"id": device_id, "credentials": {}, "protocols": {}, "added": time.time()}
            self.store.devices[device_id] = rec
        host_changed = rec.get("host") not in (None, dev["host"])
        rec["host"] = dev["host"]
        rec["name"] = dev["name"] or rec.get("name")
        rec["brand"] = dev["brand"] or rec.get("brand")
        rec["model"] = dev["model"] or rec.get("model")
        rec["mac"] = rec.get("mac") or dev.get("mac")
        rec["ids"] = sorted(set(rec.get("ids") or []) | set(dev.get("ids") or []))
        for key, info in dev["protocols"].items():
            merged = dict(rec["protocols"].get(key) or {})
            merged.update(info)
            rec["protocols"][key] = merged
        tv = self.tvs.get(rec["id"])
        if tv is None or host_changed:
            if tv is not None:
                asyncio.create_task(tv.close())
            tv = TV(rec, self.ctx)
            self.tvs[rec["id"]] = tv
        else:
            tv.sync_drivers()
        return rec["id"]

    async def add_host(self, host: str) -> str:
        try:
            ipaddress.ip_address(host)
        except ValueError as err:
            raise TVError("Enter an IP address like 192.168.1.50") from err
        ids = await self.scan(host=host)
        if not ids:
            raise TVError(f"No supported TV answered at {host}. Make sure it is on and on the same network.")
        return ids[0]

    async def update(self, device_id: str, changes: dict[str, Any]) -> None:
        tv = self.get(device_id)
        if "name" in changes:
            tv.rec["custom_name"] = (str(changes["name"]).strip() or None)
        if "mac" in changes:
            raw = str(changes["mac"] or "").strip()
            mac = normalize_mac(raw)
            if raw and not mac:
                raise TVError("That doesn't look like a MAC address (aa:bb:cc:dd:ee:ff)")
            tv.rec["mac"] = mac
        self.store.save()
        self._changed(device_id)

    async def detect_mac(self, device_id: str) -> str | None:
        tv = self.get(device_id)
        mac = await lookup_mac(tv.rec["host"])
        if mac:
            tv.rec["mac"] = mac
            self.store.save()
            self._changed(device_id)
        return mac

    async def remove(self, device_id: str) -> None:
        tv = self.tvs.pop(device_id, None)
        if tv:
            log.info("Removed %s (%s)", tv.label, tv.rec.get("host"))
            await tv.close()
        self.store.devices.pop(device_id, None)
        self.store.save()
        self.emit({"type": "devices", **self.snapshot()})

    # ---------------------------------------------------------------- pairing
    async def pair(self, device_id: str, protocol: str, step: str, code: str | None = None) -> dict[str, Any]:
        tv = self.get(device_id)
        driver = tv.drivers.get(protocol)
        if driver is None:
            raise TVError("That connection isn't available for this TV")
        if step not in ("start", "finish", "remove"):
            raise TVError("Unknown pairing step")
        log.info("%s / %s: pairing step '%s'", tv.label, driver.label, step)
        try:
            if step == "start":
                result = await driver.pair_start()
            elif step == "finish":
                await driver.pair_finish(code)
                result = {"done": True}
            else:
                await driver.unpair()
                result = {"done": True}
        except Exception as err:
            log.warning("%s / %s: pairing step '%s' failed: %s", tv.label, driver.label, step,
                        err if isinstance(err, TVError) else friendly_error(err))
            raise
        if step == "remove":
            log.info("%s / %s: unpaired", tv.label, driver.label)
        elif result.get("done"):
            log.info("%s / %s: paired", tv.label, driver.label)
        else:
            log.info("%s / %s: waiting for the code shown on the TV", tv.label, driver.label)
        self._changed(device_id)
        if result.get("done"):
            asyncio.create_task(self.refresh(device_id))
        return result

    # ---------------------------------------------------------------- group
    async def group(self, ids: list[str], action: str, value: Any) -> dict[str, str]:
        async def one(device_id: str) -> tuple[str, str]:
            try:
                await self.get(device_id).do(action, value)
                return device_id, "ok"
            except Exception as err:  # noqa: BLE001
                log.info("Group %s on %s failed: %s", action, device_id, err)
                return device_id, friendly_error(err)

        return dict(await asyncio.gather(*(one(i) for i in ids)))
