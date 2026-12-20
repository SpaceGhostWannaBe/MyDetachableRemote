"""Network scanner for the admin panel: finds every device on the local network.

How a scan works (all passive or plain TCP connects, nothing intrusive):
  1. A tiny UDP packet to every address makes the PC look each one up with ARP. Every device
     that's on the network answers ARP, even with a firewall, so the ARP table lists them.
  2. Devices that answered get a TCP connect check of common ports (no data is sent).
  3. SSDP and mDNS (the "I'm here" announcements devices make) add names and models.
  4. Reverse DNS adds host names. Each device is then labelled and checked for risky services.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import aiohttp

from .config import config_dir
from .discovery import _parse_description, _ssdp_blocking
from .netutil import MAC_RE, _arp_output, local_ipv4_addresses, normalize_mac

log = logging.getLogger(__name__)

COMMON_PORTS: dict[int, str] = {
    21: "FTP", 22: "SSH", 23: "Telnet", 53: "DNS", 80: "Web (HTTP)", 139: "NetBIOS",
    443: "Web (HTTPS)", 445: "Windows file sharing (SMB)", 515: "Printer (LPD)",
    554: "Video stream (RTSP)", 631: "Printer (IPP)", 1400: "Sonos", 1883: "MQTT (smart home)",
    3000: "LG webOS", 3001: "LG webOS (secure)", 3389: "Remote Desktop", 5000: "UPnP / NAS",
    5555: "Android debugging (ADB)", 5900: "VNC remote control", 6466: "Android TV remote",
    7000: "AirPlay", 7345: "Vizio SmartCast", 8001: "Samsung TV", 8002: "Samsung TV (secure)",
    8008: "Google Cast", 8009: "Google Cast", 8060: "Roku", 8080: "Web (alternate)",
    8443: "Web (HTTPS alternate)", 9000: "Vizio SmartCast (older)", 9100: "Printer (raw)",
    32400: "Plex", 49152: "UPnP", 62078: "iPhone/iPad sync",
}
TV_PORTS = {8060, 3000, 3001, 8001, 8002, 6466, 7345}
MDNS_LABELS = {
    "_googlecast._tcp.local.": "Google Cast", "_airplay._tcp.local.": "AirPlay",
    "_raop._tcp.local.": "AirPlay audio", "_androidtvremote2._tcp.local.": "Android TV remote",
    "_amzn-wplay._tcp.local.": "Fire TV", "_spotify-connect._tcp.local.": "Spotify Connect",
    "_ipp._tcp.local.": "Printer", "_printer._tcp.local.": "Printer", "_pdl-datastream._tcp.local.": "Printer",
    "_smb._tcp.local.": "File sharing", "_hap._tcp.local.": "HomeKit", "_homekit._tcp.local.": "HomeKit",
    "_companion-link._tcp.local.": "Apple device", "_sonos._tcp.local.": "Sonos",
    "_http._tcp.local.": "Web page", "_workstation._tcp.local.": "Computer", "_ssh._tcp.local.": "SSH",
    "_matter._tcp.local.": "Matter (smart home)", "_hue._tcp.local.": "Philips Hue",
}
MAX_HOSTS = 1024
SCAN_DIR_KEEP = 20


# --------------------------------------------------------------------------- local network info
def _run(cmd: list[str], timeout: float = 5) -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                              errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def default_gateway() -> str | None:
    if sys.platform == "win32":
        for line in _run(["route", "print", "-4"]).splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
                return parts[2]
        return None
    out = _run(["ip", "-4", "route", "show", "default"])
    match = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", out)
    if not match:
        match = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", _run(["route", "-n", "get", "default"]))
    return match.group(1) if match else None


def interfaces() -> list[dict[str, Any]]:
    """Usable IPv4 interfaces (no loopback or self-assigned 169.254 addresses), main one first."""
    out: list[dict[str, Any]] = []
    try:
        import ifaddr  # installed with zeroconf

        for adapter in ifaddr.get_adapters():
            for ip in adapter.ips:
                if not isinstance(ip.ip, str):
                    continue
                addr = ipaddress.ip_address(ip.ip)
                if addr.is_loopback or addr.is_link_local:
                    continue
                net = ipaddress.ip_network(f"{ip.ip}/{ip.network_prefix}", strict=False)
                out.append({"name": adapter.nice_name, "ip": ip.ip, "prefix": ip.network_prefix,
                            "network": str(net)})
    except Exception:  # noqa: BLE001 - fall back to a /24 guess
        for ip in local_ipv4_addresses():
            out.append({"name": "Network", "ip": ip, "prefix": 24,
                        "network": str(ipaddress.ip_network(f"{ip}/24", strict=False))})
    primary = (local_ipv4_addresses() or [None])[0]
    out.sort(key=lambda i: i["ip"] != primary)
    return out


def network_info() -> dict[str, Any]:
    ifaces = interfaces()
    return {"hostname": socket.gethostname(), "interfaces": ifaces, "gateway": default_gateway(),
            "primary_ip": ifaces[0]["ip"] if ifaces else None}


def scan_target(ip: str, prefix: int) -> ipaddress.IPv4Network:
    """The range to scan for an interface: its subnet, or the /24 around it if the subnet is huge."""
    net = ipaddress.ip_network(f"{ip}/{prefix}", strict=False)
    if net.num_addresses > MAX_HOSTS + 2:
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
    return net


# --------------------------------------------------------------------------- ARP table
def mac_is_private(mac: str | None) -> bool:
    """Phones and tablets use random 'private Wi-Fi addresses' (locally administered bit set)."""
    return bool(mac) and int(mac[:2], 16) & 0x02 == 0x02


def mac_is_group(mac: str | None) -> bool:
    return bool(mac) and int(mac[:2], 16) & 0x01 == 0x01


def parse_arp(output: str) -> list[dict[str, Any]]:
    """Entries from `arp -a` (Windows/macOS) or `ip neigh` (Linux), without broadcast/multicast."""
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in output.splitlines():
        ip_match = re.search(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])", line)
        mac_match = MAC_RE.search(line)
        if not ip_match or not mac_match:
            continue
        ip, mac = ip_match.group(1), normalize_mac(mac_match.group(0))
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        # Broadcast entries carry ff:ff:ff:ff:ff:ff, which normalize_mac rejects; x.x.x.255 can be a
        # real host on networks larger than /24.
        if not mac or mac_is_group(mac) or addr.is_multicast or ip in seen:
            continue
        seen.add(ip)
        kind = "static" if re.search(r"\b(static|PERMANENT|permanent)\b", line) else "dynamic"
        entries.append({"ip": ip, "mac": mac, "type": kind, "private_mac": mac_is_private(mac)})
    return entries


async def arp_table() -> list[dict[str, Any]]:
    return parse_arp(await asyncio.to_thread(_arp_output))


def analyze_arp(entries: list[dict[str, Any]], gateway: str | None) -> list[dict[str, Any]]:
    """Look for one MAC answering for several IPs. If one of them is the router, that's the
    classic sign of ARP spoofing (a device intercepting traffic)."""
    by_mac: dict[str, list[str]] = {}
    for e in entries:
        by_mac.setdefault(e["mac"], []).append(e["ip"])
    findings = []
    for mac, ips in by_mac.items():
        if len(ips) < 2:
            continue
        if gateway and gateway in ips:
            findings.append({"severity": "high", "title": "Possible ARP spoofing",
                             "host": gateway, "detail": f"The router's address {gateway} and "
                             f"{', '.join(i for i in ips if i != gateway)} all answer with the same hardware "
                             f"address {mac}. Another device may be intercepting network traffic. If you "
                             "don't recognise it, restart the router and check its list of connected devices."})
        else:
            findings.append({"severity": "info", "title": "Several addresses, one device",
                             "host": ips[0], "detail": f"{', '.join(ips)} share hardware address {mac}. "
                             "This is normal for routers, mesh Wi-Fi points and computers with several "
                             "addresses."})
    return findings


# --------------------------------------------------------------------------- probes
async def tcp_check(host: str, port: int, timeout: float) -> float | None:
    """Connect time in ms if the port accepts connections, else None."""
    start = time.perf_counter()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    elapsed = (time.perf_counter() - start) * 1000
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return elapsed


async def scan_ports(host: str, ports: list[int], timeout: float = 0.8,
                     sem: asyncio.Semaphore | None = None) -> dict[int, float]:
    sem = sem or asyncio.Semaphore(200)

    async def one(port: int) -> tuple[int, float | None]:
        async with sem:
            return port, await tcp_check(host, port, timeout)

    results = await asyncio.gather(*(one(p) for p in ports))
    return {p: ms for p, ms in results if ms is not None}


def _nudge(hosts: list[str]) -> None:
    """Send one empty UDP packet (discard port) to each address so the OS resolves it with ARP."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for h in hosts:
            try:
                sock.sendto(b"", (h, 9))
            except OSError:
                pass


async def reverse_dns(ip: str, timeout: float = 2.0) -> str | None:
    try:
        name = (await asyncio.wait_for(asyncio.to_thread(socket.gethostbyaddr, ip), timeout))[0]
    except (OSError, asyncio.TimeoutError):
        return None
    return None if name == ip else name


async def mdns_names(timeout: float = 3.0) -> dict[str, dict[str, Any]]:
    """{ip: {"names": [...], "services": [...], "hostname": str}} from mDNS / Bonjour."""
    out: dict[str, dict[str, Any]] = {}
    try:
        from zeroconf import IPVersion, ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
    except ImportError:
        return out
    azc = AsyncZeroconf()
    found: set[tuple[str, str]] = set()

    def on_change(zeroconf: Any, service_type: str, name: str, state_change: Any) -> None:
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            found.add((service_type, name))

    browser = AsyncServiceBrowser(azc.zeroconf, list(MDNS_LABELS), handlers=[on_change])
    try:
        await asyncio.sleep(timeout)

        async def resolve(stype: str, name: str) -> None:
            info = AsyncServiceInfo(stype, name)
            if not await info.async_request(azc.zeroconf, 2000):
                return
            instance = name[: -len(stype) - 1] if name.endswith(stype) else name
            props = {}
            for k, v in (info.properties or {}).items():
                key = k.decode(errors="replace") if isinstance(k, bytes) else str(k)
                props[key] = v.decode(errors="replace") if isinstance(v, bytes) else v
            friendly = props.get("fn") or props.get("n") or instance
            for ip in info.parsed_addresses(IPVersion.V4Only):
                entry = out.setdefault(ip, {"names": [], "services": [], "hostname": None, "model": None})
                if friendly and friendly not in entry["names"]:
                    entry["names"].append(friendly)
                label = MDNS_LABELS.get(stype, stype)
                if label not in entry["services"]:
                    entry["services"].append(label)
                if info.server and not entry["hostname"]:
                    entry["hostname"] = info.server.rstrip(".")
                model = props.get("md") or props.get("model") or props.get("ty")
                if model and not entry["model"]:
                    entry["model"] = model

        await asyncio.gather(*(resolve(t, n) for t, n in list(found)), return_exceptions=True)
    finally:
        await browser.async_cancel()
        await azc.async_close()
    return out


async def ssdp_details(session: aiohttp.ClientSession, timeout: float = 3.0) -> dict[str, dict[str, Any]]:
    """{ip: {"server", "name", "manufacturer", "model", "types"}} from SSDP / UPnP descriptions."""
    responses = await asyncio.to_thread(_ssdp_blocking, timeout, None)
    out: dict[str, dict[str, Any]] = {}
    locations: dict[str, str] = {}
    for ip, headers in responses:
        entry = out.setdefault(ip, {"server": None, "name": None, "manufacturer": None, "model": None,
                                    "types": []})
        entry["server"] = entry["server"] or headers.get("SERVER")
        st = headers.get("ST") or headers.get("NT") or ""
        if st and st not in entry["types"]:
            entry["types"].append(st)
        if headers.get("LOCATION") and ip not in locations:
            locations[ip] = headers["LOCATION"]

    async def fetch(ip: str, location: str) -> None:
        try:
            async with session.get(location, timeout=aiohttp.ClientTimeout(total=3)) as resp:
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError, UnicodeError, ValueError):
            return
        entry = out[ip]
        for dev in _parse_description(text, location)[:1]:
            entry["name"] = dev.get("friendlyName") or entry["name"]
            entry["manufacturer"] = dev.get("manufacturer") or entry["manufacturer"]
            entry["model"] = " ".join(x for x in (dev.get("modelName"), dev.get("modelNumber")) if x) or None
            if dev.get("deviceType") and dev["deviceType"] not in entry["types"]:
                entry["types"].append(dev["deviceType"])

    await asyncio.gather(*(fetch(ip, loc) for ip, loc in locations.items()), return_exceptions=True)
    return out


# --------------------------------------------------------------------------- classification
def classify(h: dict[str, Any], gateway: str | None, own_ips: set[str],
             known_tvs: dict[str, dict[str, Any]]) -> None:
    """Fill in kind, label, can_add_tv and notes for one host (in place)."""
    ports = set(h["ports"])
    text = " ".join(filter(None, [h.get("hostname"), h.get("manufacturer"), h.get("model"),
                                  *h.get("names", []), *h.get("services", []),
                                  *(h.get("upnp_types") or [])])).lower()
    tv = known_tvs.get(h["ip"]) or (known_tvs.get(h["mac"]) if h.get("mac") else None)
    kind, label = "unknown", "Unknown device"
    if h["ip"] in own_ips:
        kind, label = "this_pc", "This PC"
    elif h["ip"] == gateway:
        kind, label = "router", "Router (gateway)"
    elif tv:
        kind, label = "tv", f"TV in TV Commander: {tv['name']}"
    elif ports & TV_PORTS or re.search(r"\b(tv|bravia|webos|tizen|roku|viera|aquos|fire ?tv)\b", text):
        kind, label = "tv_candidate", "Looks like a TV or streaming device"
    elif re.search(r"\b(ps[345]|playstation|xbox|nintendo)\b|ps[345]-", text):
        kind, label = "console", "Game console"
    elif re.search(r"\b(archer|deco|eero|orbi|velop|extender|repeater|access ?point|mesh)", text) \
            and not re.search(r"wps access point", text):
        kind, label = "access_point", "Wi-Fi access point or extender"
    elif {"Google Cast"} & set(h.get("services", [])) or 8009 in ports:
        kind, label = "cast", "Google Cast device (speaker, display or Chromecast)"
    elif ports & {631, 9100, 515} or "printer" in text:
        kind, label = "printer", "Printer"
    elif 1400 in ports or "sonos" in text:
        kind, label = "speaker", "Sonos speaker"
    elif 62078 in ports or "apple device" in text or "iphone" in text or "ipad" in text:
        kind, label = "apple", "iPhone, iPad or Mac"
    elif 7000 in ports or "airplay" in text:
        kind, label = "apple", "AirPlay device"
    elif 32400 in ports:
        kind, label = "media_server", "Plex media server"
    elif 554 in ports or "camera" in text:
        kind, label = "camera", "Camera"
    elif ports & {3389, 445, 139}:
        kind, label = "computer", "Windows computer"
    elif 22 in ports:
        kind, label = "computer", "Computer or server (SSH)"
    elif 5000 in ports or re.search(r"\b(nas|synology|qnap)\b", text):
        kind, label = "nas", "Network storage or hub"
    elif re.search(r"(laptop|desktop|thinkbook|thinkpad|macbook|imac|surface|\bpc\b|-pc\b|\bpc-)", text):
        kind, label = "computer", "Computer"
    elif h.get("private_mac") or re.search(r"\b(iphone|ipad|watch|galaxy|pixel|android)", text):
        kind, label = "phone", "Phone, tablet or watch"
    h["kind"], h["label"] = kind, label
    h["known_tv_id"] = tv["id"] if tv else None
    h["can_add_tv"] = kind == "tv_candidate"
    h["notes"] = security_notes(h, gateway)


def security_notes(h: dict[str, Any], gateway: str | None) -> list[dict[str, str]]:
    ports, notes = set(h["ports"]), []

    def add(sev: str, title: str, detail: str) -> None:
        notes.append({"severity": sev, "title": title, "detail": detail})

    if 23 in ports:
        add("high", "Telnet is open", "Telnet sends passwords without encryption. Turn it off in the "
            "device's settings, or use SSH instead.")
    if 5555 in ports:
        add("high", "Android debugging (ADB) is open", "Any device on your Wi-Fi can ask to control this "
            "device. Turn off ADB / network debugging when you don't need it (TV Commander only needs it "
            "for Fire TV control).")
    if 21 in ports:
        add("medium", "FTP is open", "FTP sends files and passwords without encryption.")
    if 5900 in ports:
        add("medium", "VNC remote control is open", "Make sure it has a strong password, or turn it off.")
    if 3389 in ports and h.get("kind") != "this_pc":
        add("medium", "Remote Desktop is open", "Fine if you use it. Otherwise turn it off in Windows "
            "Settings > System > Remote Desktop.")
    if 1883 in ports:
        add("medium", "MQTT is open", "Smart-home message broker. Make sure it requires a password.")
    if h["ip"] == gateway:
        if any("InternetGatewayDevice" in t for t in h.get("upnp_types") or []):
            add("medium", "UPnP is on in the router", "Apps and devices can open ports to the internet "
                "without asking. Many consoles need it; if yours don't, turn UPnP off in the router.")
        if 80 in ports and 443 not in ports:
            add("info", "Router settings page has no HTTPS", "Only sign in to it from a trusted device.")
    if h.get("private_mac"):
        add("info", "Private Wi-Fi address", "This device uses a random hardware address (normal for "
            "phones), so it can show up as a new device after a while.")
    return notes


# --------------------------------------------------------------------------- the scan
async def run_scan(session: aiohttp.ClientSession, network: str | None = None,
                   known_tvs: dict[str, dict[str, Any]] | None = None,
                   progress: Callable[[str, int, int], None] | None = None,
                   previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Scan one subnet (default: the main interface's) and return a full result."""
    started = time.time()
    info = network_info()
    gateway = info["gateway"]
    own_ips = {i["ip"] for i in info["interfaces"]}
    if network:
        net = ipaddress.ip_network(network, strict=False)
        iface = next((i for i in info["interfaces"]
                      if ipaddress.ip_address(i["ip"]) in net), None)
        if iface is None:
            raise ValueError("You can only scan a network this PC is connected to.")
        if net.num_addresses > MAX_HOSTS + 2:
            net = scan_target(iface["ip"], iface["prefix"])
    else:
        if not info["interfaces"]:
            raise ValueError("This PC isn't connected to a network.")
        iface = info["interfaces"][0]
        net = scan_target(iface["ip"], iface["prefix"])
    addresses = [str(a) for a in net.hosts()]
    if gateway and ipaddress.ip_address(gateway) not in net:
        # The default route goes elsewhere (a phone tether, a VPN): assume this network's router is .1.
        gateway = addresses[0] if addresses else None
    report = progress or (lambda *_: None)

    # Passes 3 (announcements) run alongside passes 1-2.
    ssdp_task = asyncio.create_task(ssdp_details(session))
    mdns_task = asyncio.create_task(mdns_names())

    report("Finding devices", 0, len(addresses))
    for _ in range(2):
        await asyncio.to_thread(_nudge, addresses)
        await asyncio.sleep(1.2)
    arp = [e for e in await arp_table() if ipaddress.ip_address(e["ip"]) in net]
    alive: dict[str, dict[str, Any]] = {}
    for e in arp:
        alive[e["ip"]] = {"ip": e["ip"], "mac": e["mac"], "sources": ["arp"]}
    for ip in own_ips:
        if ipaddress.ip_address(ip) in net:
            alive.setdefault(ip, {"ip": ip, "mac": None, "sources": ["self"]})

    if len(alive) <= 1:
        # No ARP table available (or empty): fall back to a TCP sweep of a few common ports.
        sem = asyncio.Semaphore(256)
        sweep_ports = [80, 443, 22, 445, 8008, 8060, 62078, 7000]
        done = 0

        async def sweep(ip: str) -> None:
            nonlocal done
            hit = await scan_ports(ip, sweep_ports, 0.6, sem)
            done += 1
            if done % 16 == 0:
                report("Finding devices", done, len(addresses))
            if hit:
                alive.setdefault(ip, {"ip": ip, "mac": None, "sources": []})["sources"].append("tcp")

        await asyncio.gather(*(sweep(ip) for ip in addresses))

    hosts = list(alive.values())
    report("Checking services", 0, len(hosts))
    sem = asyncio.Semaphore(200)
    port_list = sorted(COMMON_PORTS)
    done = 0

    async def detail(h: dict[str, Any]) -> None:
        nonlocal done
        open_ports, name = await asyncio.gather(scan_ports(h["ip"], port_list, 0.8, sem), reverse_dns(h["ip"]))
        h["ports"] = sorted(open_ports)
        h["port_names"] = {str(p): COMMON_PORTS.get(p, "") for p in h["ports"]}
        h["latency_ms"] = round(min(open_ports.values()), 1) if open_ports else None
        h["hostname"] = name
        if open_ports and "tcp" not in h["sources"]:
            h["sources"].append("tcp")
        done += 1
        report("Checking services", done, len(hosts))

    await asyncio.gather(*(detail(h) for h in hosts))
    ssdp, mdns = await asyncio.gather(ssdp_task, mdns_task, return_exceptions=True)
    ssdp = ssdp if isinstance(ssdp, dict) else {}
    mdns = mdns if isinstance(mdns, dict) else {}

    by_ip = {h["ip"]: h for h in hosts}
    for ip in set(ssdp) | set(mdns):
        if ip not in by_ip and ipaddress.ip_address(ip) in net:
            # Announced itself but wasn't in the ARP table yet.
            h = {"ip": ip, "mac": None, "sources": [], "ports": [], "port_names": {}, "latency_ms": None,
                 "hostname": None}
            by_ip[ip] = h
            hosts.append(h)
    for h in hosts:
        h.setdefault("names", [])
        h.setdefault("services", [])
        s, m = ssdp.get(h["ip"]), mdns.get(h["ip"])
        if s:
            h["sources"].append("ssdp")
            if s.get("name"):
                h["names"].append(s["name"])
            h["manufacturer"] = s.get("manufacturer")
            h["model"] = s.get("model")
            h["server"] = s.get("server")
            h["upnp_types"] = s.get("types")
        if m:
            h["sources"].append("mdns")
            h["names"] += [n for n in m["names"] if n not in h["names"]]
            h["services"] = m["services"]
            h["hostname"] = h.get("hostname") or m.get("hostname")
            h["model"] = h.get("model") or m.get("model")
        h["private_mac"] = mac_is_private(h.get("mac"))
        h["name"] = ((info["hostname"] if h["ip"] in own_ips else None)
                     or (h["names"][0] if h["names"] else None) or h.get("hostname"))
        classify(h, gateway, own_ips, known_tvs or {})

    # Compare with the previous scan of the same network.
    gone: list[dict[str, Any]] = []
    if previous and previous.get("network") == str(net):
        # Pair each device with one from the last scan: same hardware address and IP, then same
        # hardware address (it got a new IP), then same IP when a hardware address is unknown.
        unmatched = list(previous.get("hosts", []))
        rules = [
            lambda h, p: bool(h.get("mac")) and h.get("mac") == p.get("mac") and h["ip"] == p["ip"],
            lambda h, p: bool(h.get("mac")) and h.get("mac") == p.get("mac"),
            lambda h, p: h["ip"] == p["ip"] and not (h.get("mac") and p.get("mac")),
        ]
        for h in hosts:
            h["new"] = True
        for rule in rules:
            for h in hosts:
                if not h["new"]:
                    continue
                match = next((p for p in unmatched if rule(h, p)), None)
                if match is not None:
                    unmatched.remove(match)
                    h["new"] = False
        gone = [{"ip": p["ip"], "mac": p.get("mac"), "name": p.get("name"), "label": p.get("label")}
                for p in unmatched]
    else:
        for h in hosts:
            h["new"] = False

    hosts.sort(key=lambda h: ipaddress.ip_address(h["ip"]))
    findings = analyze_arp(arp, gateway)
    for h in hosts:
        for n in h["notes"]:
            findings.append({**n, "host": h["ip"], "device": h.get("name") or h["label"]})
    order = {"high": 0, "medium": 1, "info": 2}
    findings.sort(key=lambda f: (order.get(f["severity"], 3), ipaddress.ip_address(f["host"])))
    kinds: dict[str, int] = {}
    for h in hosts:
        kinds[h["kind"]] = kinds.get(h["kind"], 0) + 1
    result = {
        "id": time.strftime("%Y%m%d-%H%M%S", time.localtime(started)),
        "started": started, "duration_s": round(time.time() - started, 1),
        "network": str(net), "interface": iface, "gateway": gateway,
        "hosts": hosts, "gone": gone, "findings": findings,
        "summary": {"devices": len(hosts), "kinds": kinds, "new": sum(1 for h in hosts if h["new"]),
                    "gone": len(gone), "high": sum(1 for f in findings if f["severity"] == "high"),
                    "medium": sum(1 for f in findings if f["severity"] == "medium")},
    }
    log.info("Network scan of %s: %d devices (%d new, %d gone), %d high / %d medium findings, %.1fs",
             net, len(hosts), result["summary"]["new"], len(gone), result["summary"]["high"],
             result["summary"]["medium"], result["duration_s"])
    return result


# --------------------------------------------------------------------------- history
def scans_dir() -> Path:
    path = config_dir() / "scans"
    path.mkdir(exist_ok=True)
    return path


def save_scan(result: dict[str, Any]) -> None:
    path = scans_dir() / f"scan-{result['id']}.json"
    path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    for old in sorted(scans_dir().glob("scan-*.json"))[:-SCAN_DIR_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass


def load_scans() -> list[dict[str, Any]]:
    out = []
    for path in sorted(scans_dir().glob("scan-*.json"), reverse=True):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def load_scan(scan_id: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"\d{8}-\d{6}", scan_id):
        return None
    path = scans_dir() / f"scan-{scan_id}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
