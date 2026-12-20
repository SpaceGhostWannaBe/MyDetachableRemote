"""Find TVs on the local network.

Three passes, merged per IP address:
  1. SSDP / UPnP (Roku, LG, Samsung, Sony, Vizio, DLNA renderers, DIAL devices)
  2. mDNS / Bonjour (Google Cast, Android TV remote, Fire TV, AirPlay metadata)
  3. Port fingerprinting of every candidate to confirm which control APIs answer
"""

from __future__ import annotations

import asyncio
import logging
import re
import select
import socket
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urljoin, urlparse

import aiohttp

from .drivers import ddp
from .netutil import local_ipv4_addresses, lookup_mac, normalize_mac, open_ports

log = logging.getLogger(__name__)

SSDP_ADDR = ("239.255.255.250", 1900)
SEARCH_TARGETS = [
    "ssdp:all",
    "roku:ecp",
    "urn:dial-multiscreen-org:service:dial:1",
    "urn:schemas-upnp-org:device:MediaRenderer:1",
    "urn:lge-com:service:webos-second-screen:1",
    "urn:samsung.com:device:RemoteControlReceiver:1",
    "urn:schemas-sony-com:service:ScalarWebAPI:1",
]
MDNS_TYPES = [
    "_googlecast._tcp.local.",
    "_androidtvremote2._tcp.local.",
    "_amzn-wplay._tcp.local.",
    "_airplay._tcp.local.",
]
TV_BRANDS = ("samsung", "lg", "sony", "vizio", "tcl", "hisense", "panasonic", "philips", "sharp",
             "toshiba", "insignia", "roku", "element", "westinghouse", "skyworth", "xiaomi", "onn")
PROBE_PORTS = [8060, 8001, 3000, 3001, 6466, 8009, 5555, 7345, 9000, 80]
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=3)


def _new_candidate(host: str) -> dict[str, Any]:
    return {"host": host, "names": [], "brand": None, "model": None, "mac": None,
            "ids": set(), "protocols": {}, "hints": set()}


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# --------------------------------------------------------------------------- SSDP
def _ssdp_blocking(timeout: float, unicast_host: str | None) -> list[tuple[str, dict[str, str]]]:
    socks = []
    for ip in local_ipv4_addresses():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.bind((ip, 0))
            s.setblocking(False)
            socks.append(s)
        except OSError:
            continue
    target = (unicast_host, 1900) if unicast_host else SSDP_ADDR
    for _ in range(2):
        for s in socks:
            for st in SEARCH_TARGETS:
                msg = (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
                       f"MX: 2\r\nST: {st}\r\n\r\n").encode()
                try:
                    s.sendto(msg, target)
                except OSError:
                    pass
    responses: list[tuple[str, dict[str, str]]] = []
    deadline = time.monotonic() + timeout
    while socks and time.monotonic() < deadline:
        ready, _, _ = select.select(socks, [], [], 0.2)
        for s in ready:
            try:
                data, addr = s.recvfrom(65535)
            except OSError:
                continue
            text = data.decode(errors="replace")
            headers = {k.strip().upper(): v.strip()
                       for k, v in re.findall(r"^([^:\r\n]+):(.*)$", text, re.M)}
            responses.append((addr[0], headers))
    for s in socks:
        s.close()
    return responses


def _parse_description(xml_text: str, location: str) -> list[dict[str, Any]]:
    """Return every <device> (root + embedded) with its services."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    base = location
    for el in root.iter():
        if _strip_ns(el.tag) == "URLBase" and el.text:
            base = el.text.strip()
    devices = []
    for dev in root.iter():
        if _strip_ns(dev.tag) != "device":
            continue
        fields: dict[str, Any] = {"services": []}
        for child in dev:
            name = _strip_ns(child.tag)
            if name in ("deviceType", "friendlyName", "manufacturer", "modelName", "modelNumber", "UDN"):
                fields[name] = (child.text or "").strip()
            elif name == "serviceList":
                for svc in child:
                    entry = {_strip_ns(c.tag): (c.text or "").strip() for c in svc}
                    if entry.get("controlURL"):
                        entry["controlURL"] = urljoin(base, entry["controlURL"])
                    fields["services"].append(entry)
        devices.append(fields)
    return devices


async def _ssdp(session: aiohttp.ClientSession, cands: dict[str, dict], timeout: float,
                unicast_host: str | None) -> None:
    responses = await asyncio.to_thread(_ssdp_blocking, timeout, unicast_host)
    locations: dict[str, str] = {}
    for ip, h in responses:
        if unicast_host and ip != unicast_host:
            continue
        c = cands.setdefault(ip, _new_candidate(ip))
        server, st = h.get("SERVER", ""), h.get("ST", "")
        if st == "roku:ecp" or "roku" in server.lower():
            port = urlparse(h.get("LOCATION", "")).port or 8060
            c["protocols"].setdefault("roku", {"port": port})
        if "webos-second-screen" in st or "webos" in server.lower():
            c["hints"].add("webos")
        if "dial-multiscreen" in st:
            c["hints"].add("dial")
        if "MediaRenderer" in st:
            c["hints"].add("renderer")
        if "ScalarWebAPI" in st:
            c["hints"].add("sony")
        if "samsung.com:device:RemoteControlReceiver" in st:
            c["hints"].add("samsung")
        if h.get("LOCATION"):
            locations[h["LOCATION"]] = ip

    async def fetch(location: str, ip: str) -> None:
        try:
            async with session.get(location, timeout=HTTP_TIMEOUT) as resp:
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError, UnicodeError):
            return
        c = cands[ip]
        if "X_ScalarWebAPI" in text:
            c["hints"].add("sony")
        for dev in _parse_description(text, location):
            maker = dev.get("manufacturer", "")
            if dev.get("UDN"):
                c["ids"].add(dev["UDN"].lower())
            if dev.get("friendlyName"):
                c["names"].append(("ssdp", dev["friendlyName"]))
            low = maker.lower()
            for brand in TV_BRANDS:
                if re.match(rf"{brand}\b", low):
                    c["brand"] = c["brand"] or maker.split()[0].rstrip(".,")
                    c["hints"].add("tvbrand")
            if dev.get("modelName") and not c["model"]:
                if not re.fullmatch(r"(?i)(lg (smart )?tv|samsung tv|.*renderer.*)", dev["modelName"]):
                    c["model"] = dev["modelName"]
            looks_tv = re.search(r"(?i)\b(tv|viera|bravia|aquos|regza)\b",
                                 " ".join([dev.get("friendlyName", ""), dev.get("modelName", ""),
                                           dev.get("deviceType", "")]))
            if looks_tv:
                c["hints"].add("tvname")
            for svc in dev["services"]:
                if "RenderingControl" in svc.get("serviceType", "") and svc.get("controlURL"):
                    c.setdefault("_dlna", {"rc_url": svc["controlURL"], "rc_type": svc["serviceType"],
                                           "location": location})

    await asyncio.gather(*(fetch(loc, ip) for loc, ip in locations.items()))


# --------------------------------------------------------------------------- mDNS
async def _mdns(cands: dict[str, dict], timeout: float, only_host: str | None) -> None:
    try:
        from zeroconf import IPVersion, ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
    except ImportError:
        return
    azc = AsyncZeroconf()
    found: set[tuple[str, str]] = set()

    def on_change(zeroconf: Any, service_type: str, name: str, state_change: Any) -> None:
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            found.add((service_type, name))

    browser = AsyncServiceBrowser(azc.zeroconf, MDNS_TYPES, handlers=[on_change])
    try:
        await asyncio.sleep(timeout)

        async def resolve(stype: str, name: str) -> None:
            info = AsyncServiceInfo(stype, name)
            if not await info.async_request(azc.zeroconf, 2500):
                return
            props = {}
            for k, v in (info.properties or {}).items():
                key = k.decode(errors="replace") if isinstance(k, bytes) else str(k)
                props[key] = v.decode(errors="replace") if isinstance(v, bytes) else v
            instance = name[: -len(stype) - 1] if name.endswith(stype) else name
            for ip in info.parsed_addresses(IPVersion.V4Only):
                if only_host and ip != only_host:
                    continue
                c = cands.setdefault(ip, _new_candidate(ip))
                if stype.startswith("_googlecast"):
                    md = props.get("md") or ""
                    try:
                        video = int(props.get("ca") or 1) & 1
                    except ValueError:
                        video = 1
                    if "Group" in md or not video:
                        continue
                    c["protocols"]["cast"] = {"port": info.port, "uuid": props.get("id"),
                                              "name": props.get("fn"), "model": md}
                    if props.get("id"):
                        c["ids"].add("cast:" + props["id"].lower())
                    if props.get("fn"):
                        c["names"].append(("cast", props["fn"]))
                    if md and not c["model"]:
                        c["model"] = md
                elif stype.startswith("_androidtvremote2"):
                    c["protocols"]["androidtv"] = {"port": info.port}
                    c["names"].append(("androidtv", instance))
                    if props.get("bt"):
                        c["ids"].add("bt:" + str(props["bt"]).lower())
                elif stype.startswith("_amzn-wplay"):
                    c["hints"].add("firetv")
                    c["brand"] = c["brand"] or "Amazon"
                    if props.get("n"):
                        c["names"].append(("firetv", props["n"]))
                elif stype.startswith("_airplay"):
                    maker = props.get("manufacturer") or ""
                    model = props.get("model") or ""
                    if model.lower().startswith("appletv") or maker.lower() == "apple inc.":
                        c["hints"].add("apple")
                        continue
                    if maker:
                        c["brand"] = c["brand"] or maker
                        c["hints"].add("tvbrand")
                    if model and not c["model"]:
                        c["model"] = model
                    c["names"].append(("airplay", instance))

        await asyncio.gather(*(resolve(t, n) for t, n in list(found)))
    finally:
        await browser.async_cancel()
        await azc.async_close()


# --------------------------------------------------------------------------- probing
async def _get_json(session: aiohttp.ClientSession, method: str, url: str, **kw: Any) -> Any:
    try:
        async with session.request(method, url, timeout=HTTP_TIMEOUT, ssl=False, **kw) as resp:
            if resp.status >= 400:
                return None
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError):
        return None


async def cast_protocol(session: aiohttp.ClientSession, host: str) -> dict[str, Any]:
    """The protocol record for a Cast receiver at host (port 8009 answering)."""
    info = await _get_json(session, "GET", f"http://{host}:8008/setup/eureka_info?params=name,device_info,ssdp_udn")
    info = info if isinstance(info, dict) else {}
    return {"port": 8009, "uuid": (info.get("ssdp_udn") or "").replace("-", ""),
            "name": info.get("name"), "model": (info.get("device_info") or {}).get("model_name")}


async def _probe(session: aiohttp.ClientSession, c: dict[str, Any], thorough: bool) -> None:
    host = c["host"]
    ports = await open_ports(host, PROBE_PORTS, 1.0)
    protos = c["protocols"]

    if 8060 in ports:
        try:
            async with session.get(f"http://{host}:8060/query/device-info", timeout=HTTP_TIMEOUT) as r:
                text = await r.text()
            if "<device-info" in text:
                get = lambda t: (re.search(rf"<{t}>([^<]*)</{t}>", text) or [None, None])[1]  # noqa: E731
                protos["roku"] = {"port": 8060}
                c["names"].insert(0, ("roku", get("user-device-name") or get("friendly-device-name")
                                      or get("default-device-name")))
                c["model"] = get("friendly-model-name") or get("model-name") or c["model"]
                c["brand"] = get("vendor-name") or "Roku"
                c["mac"] = c["mac"] or normalize_mac(get("wifi-mac") or get("ethernet-mac"))
                if get("device-id"):
                    c["ids"].add("roku:" + get("device-id").lower())
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass

    if 8001 in ports:
        data = await _get_json(session, "GET", f"http://{host}:8001/api/v2/")
        dev = (data or {}).get("device") if isinstance(data, dict) else None
        if dev:
            token_auth = str(dev.get("TokenAuthSupport", "")).lower() == "true"
            protos["samsung"] = {"port": 8002 if token_auth else 8001}
            c["brand"] = "Samsung"
            c["model"] = dev.get("modelName") or c["model"]
            c["names"].insert(0, ("samsung", dev.get("name")))
            c["mac"] = c["mac"] or normalize_mac(dev.get("wifiMac"))
            if dev.get("duid"):
                c["ids"].add(str(dev["duid"]).lower())

    is_lg = "webos" in c["hints"] or (c["brand"] or "").lower().startswith("lg")
    if (3000 in ports or 3001 in ports) and is_lg:
        protos["webos"] = {}
        c["brand"] = "LG"

    if 6466 in ports and "androidtv" not in protos:
        protos["androidtv"] = {"port": 6466}

    if 5555 in ports and (thorough or "firetv" in c["hints"] or "androidtv" in protos):
        protos["adb"] = {"port": 5555}
    elif "firetv" in c["hints"]:
        protos["adb"] = {"port": 5555, "disabled": True}

    for port in (7345, 9000):
        if port in ports and "vizio" not in protos and (thorough or (c["brand"] or "").lower().startswith("vizio")
                                                        or c["hints"] & {"dial", "tvbrand"}):
            data = await _get_json(session, "GET", f"https://{host}:{port}/state/device/deviceinfo")
            if isinstance(data, dict) and any(k.upper() == "STATUS" for k in data):
                protos["vizio"] = {"port": port}
                c["brand"] = "Vizio"

    # After the brand checks: Vizio TVs have Cast built in but often show no other hint for it.
    if 8009 in ports and "cast" not in protos and (thorough or c["hints"] & {"dial", "tvbrand", "tvname"}
                                                   or "vizio" in protos):
        protos["cast"] = await cast_protocol(session, host)
        if protos["cast"].get("name"):
            c["names"].append(("cast", protos["cast"]["name"]))

    if 80 in ports and ("sony" in c["hints"] or (c["brand"] or "").lower().startswith("sony") or thorough):
        data = await _get_json(session, "POST", f"http://{host}/sony/system",
                               json={"method": "getInterfaceInformation", "id": 1, "params": [], "version": "1.0"})
        result = (data or {}).get("result") if isinstance(data, dict) else None
        if result:
            info = result[0] if isinstance(result, list) and result else {}
            protos["sony"] = {}
            c["brand"] = "Sony"
            c["model"] = info.get("modelName") or c["model"]

    if c.get("_dlna") and (protos or c["hints"] & {"tvbrand", "tvname"}):
        protos["dlna"] = c["_dlna"]


# --------------------------------------------------------------------------- public
def _clean_name(name: str) -> str:
    name = re.sub(r"^\[(\w+)\]\s*", r"\1 ", name or "").strip()
    return re.sub(r"\s+", " ", name)


async def _playstation(cands: dict[str, dict], timeout: float, only_host: str | None) -> None:
    """PS5/PS4 consoles answer DDP status queries (no login), on or in rest mode."""
    # A console in rest mode can be slow to answer the first query: use the whole scan window.
    found = await ddp.discover(timeout, only_host)
    for ip, reply in found.items():
        c = cands.setdefault(ip, _new_candidate(ip))
        console = reply.get("host-type") or "PlayStation"
        c["protocols"]["playstation"] = {"console": console, "name": reply.get("host-name"),
                                         "system_version": reply.get("system-version")}
        c["brand"] = "Sony"
        c["model"] = c["model"] or {"PS5": "PlayStation 5", "PS4": "PlayStation 4"}.get(console, console)
        if reply.get("host-name"):
            c["names"].insert(0, ("playstation", reply["host-name"]))
        if reply.get("host-id"):
            c["ids"].add("playstation:" + reply["host-id"].lower())


def _finalize(c: dict[str, Any]) -> dict[str, Any] | None:
    protos = c["protocols"]
    if not protos or ("apple" in c["hints"] and set(protos) <= {"dlna"}):
        return None
    brand = c["brand"]
    if not brand:
        for key, label in (("roku", "Roku"), ("webos", "LG"), ("samsung", "Samsung"), ("sony", "Sony"),
                           ("vizio", "Vizio"), ("androidtv", "Android TV"), ("cast", "Google Cast")):
            if key in protos:
                brand = label
                break
    order = ["playstation", "roku", "samsung", "cast", "androidtv", "ssdp", "firetv", "airplay"]
    names = sorted((n for n in c["names"] if n[1]), key=lambda n: order.index(n[0]) if n[0] in order else 99)
    name = _clean_name(names[0][1]) if names else f"{brand or 'TV'} ({c['host']})"
    return {
        "host": c["host"], "name": name, "brand": brand, "model": c["model"], "mac": c["mac"],
        "ids": sorted(c["ids"]), "protocols": protos,
    }


async def scan(session: aiohttp.ClientSession, timeout: float = 3.5, host: str | None = None) -> list[dict[str, Any]]:
    """Scan the LAN (or a single host) and return one dict per TV found."""
    cands: dict[str, dict[str, Any]] = {}
    if host:
        cands[host] = _new_candidate(host)
    results = await asyncio.gather(
        _ssdp(session, cands, timeout, host),
        _mdns(cands, timeout, host),
        _playstation(cands, timeout, host),
        return_exceptions=True,
    )
    for res in results:
        if isinstance(res, Exception):
            log.warning("discovery pass failed: %r", res)

    interesting = {"webos", "samsung", "sony", "dial", "renderer", "tvbrand", "tvname", "firetv"}
    targets = [c for ip, c in cands.items()
               if ip == host or c["protocols"] or c["hints"] & interesting]
    await asyncio.gather(*(_probe(session, c, thorough=(c["host"] == host)) for c in targets))

    found = []
    for c in targets:
        dev = _finalize(c)
        if dev:
            if not dev["mac"]:
                dev["mac"] = await lookup_mac(dev["host"])
            found.append(dev)
    return found
