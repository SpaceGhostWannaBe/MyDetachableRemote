"""Standard network diagnostic tools for the admin panel (defensive, home-network use).

Ping, traceroute and DNS lookups work with any address, like the commands built into Windows.
Tools that probe a device's services (port scan, banner, TLS check) only accept addresses on
your local network, so the panel can't be used to probe other people's systems. No tool tries
passwords or sends exploit traffic.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
import ssl
import sys
import time
from datetime import datetime, timezone
from typing import Any

from .drivers import TVError
from .netscan import COMMON_PORTS, _run, analyze_arp, arp_table, default_gateway, scan_ports
from .netutil import normalize_mac, wake_on_lan

HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
TLS_PORTS = {443, 8443, 3001, 8002, 7345, 9000, 636, 993, 995, 465}
MAX_PORTS = 2048


def _check_name(host: str) -> str:
    host = (host or "").strip()
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not HOST_RE.match(host) or ".." in host:
        raise TVError("Enter an IP address or a host name, like 192.168.1.50 or router.local")
    return host


async def _resolve(host: str) -> str:
    host = _check_name(host)
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        infos = await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, host, None, socket.AF_INET), 5)
    except (OSError, asyncio.TimeoutError) as err:
        raise TVError(f"Couldn't find {host} (DNS lookup failed)") from err
    return infos[0][4][0]


def is_local(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_private or addr.is_link_local or addr.is_loopback


async def local_target(host: str) -> str:
    """Resolve and insist on a local-network address (for tools that probe services)."""
    ip = await _resolve(host)
    if not is_local(ip):
        raise TVError(f"{host} ({ip}) isn't on your local network. Port scans, banner and certificate "
                      "checks only work on devices in your home (private addresses like 192.168.x.x).")
    return ip


# --------------------------------------------------------------------------- ping / traceroute
def parse_ping(output: str) -> dict[str, Any]:
    times = [float(t.replace(",", ".")) for t in
             re.findall(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", "\n".join(
                 line for line in output.splitlines() if "ttl" in line.lower()))]
    return {"replies": len(times), "min_ms": min(times) if times else None,
            "avg_ms": round(sum(times) / len(times), 1) if times else None,
            "max_ms": max(times) if times else None}


async def ping(host: str, count: int = 4) -> dict[str, Any]:
    target = _check_name(host)
    count = max(1, min(int(count or 4), 10))
    if sys.platform == "win32":
        cmd = ["ping", "-n", str(count), "-w", "1000", target]
    else:
        cmd = ["ping", "-c", str(count), "-W", "1", target]
    output = await asyncio.to_thread(_run, cmd, count * 2 + 8)
    stats = parse_ping(output)
    return {"tool": "ping", "target": target, "sent": count, **stats,
            "loss_pct": round(100 * (count - stats["replies"]) / count), "output": output.strip()}


def parse_traceroute(output: str) -> list[dict[str, Any]]:
    hops = []
    for line in output.splitlines():
        m = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if not m:
            continue
        rest = m.group(2)
        ip = re.findall(r"(\d{1,3}(?:\.\d{1,3}){3})", rest)
        times = [float(t) for t in re.findall(r"<?(\d+(?:\.\d+)?)\s*ms", rest)]
        hops.append({"hop": int(m.group(1)), "ip": ip[-1] if ip else None,
                     "ms": round(sum(times) / len(times), 1) if times else None})
    return hops


async def traceroute(host: str, max_hops: int = 20) -> dict[str, Any]:
    target = _check_name(host)
    max_hops = max(1, min(int(max_hops or 20), 30))
    if sys.platform == "win32":
        cmd = ["tracert", "-d", "-h", str(max_hops), "-w", "800", target]
    else:
        cmd = ["traceroute", "-n", "-m", str(max_hops), "-w", "1", target]
    output = await asyncio.to_thread(_run, cmd, max_hops * 3 + 10)
    return {"tool": "traceroute", "target": target, "hops": parse_traceroute(output), "output": output.strip()}


# --------------------------------------------------------------------------- DNS
async def dns_lookup(host: str) -> dict[str, Any]:
    target = _check_name(host)
    result: dict[str, Any] = {"tool": "dns", "target": target, "addresses": [], "reverse": None,
                              "aliases": []}
    try:
        ipaddress.ip_address(target)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip:
        try:
            name, aliases, _ = await asyncio.wait_for(asyncio.to_thread(socket.gethostbyaddr, target), 5)
            result["reverse"], result["aliases"] = name, aliases
        except (OSError, asyncio.TimeoutError):
            result["reverse"] = None
        result["addresses"] = [target]
    else:
        start = time.perf_counter()
        try:
            infos = await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, target, None), 5)
        except (OSError, asyncio.TimeoutError) as err:
            raise TVError(f"No DNS answer for {target}") from err
        result["lookup_ms"] = round((time.perf_counter() - start) * 1000, 1)
        seen: list[str] = []
        for info in infos:
            addr = info[4][0]
            if addr not in seen:
                seen.append(addr)
        result["addresses"] = seen
    return result


# --------------------------------------------------------------------------- ports
def parse_ports(spec: str | None) -> list[int]:
    """'common' (default), or a list/ranges like '22,80,443,8000-8100'."""
    spec = (spec or "common").strip().lower()
    if spec in ("common", ""):
        return sorted(COMMON_PORTS)
    ports: set[int] = set()
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise TVError("Ports should look like 22,80,443 or 1-1024")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if not (1 <= lo <= hi <= 65535):
            raise TVError("Ports must be between 1 and 65535")
        ports.update(range(lo, hi + 1))
        if len(ports) > MAX_PORTS:
            raise TVError(f"Scan at most {MAX_PORTS} ports at a time")
    return sorted(ports)


async def port_scan(host: str, ports: str | None = None) -> dict[str, Any]:
    ip = await local_target(host)
    port_list = parse_ports(ports)
    start = time.perf_counter()
    found = await scan_ports(ip, port_list, 0.8, asyncio.Semaphore(200))
    return {"tool": "ports", "target": host, "ip": ip, "scanned": len(port_list),
            "duration_s": round(time.perf_counter() - start, 1),
            "open": [{"port": p, "service": COMMON_PORTS.get(p, ""), "ms": round(ms, 1)}
                     for p, ms in sorted(found.items())]}


# --------------------------------------------------------------------------- banner / TLS
def _printable(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    return "".join(c if c.isprintable() or c in "\r\n\t" else "." for c in text).strip()


async def banner(host: str, port: int) -> dict[str, Any]:
    """What a service says about itself: the greeting it sends, or the headers of a web page."""
    ip = await local_target(host)
    port = int(port)
    if not 1 <= port <= 65535:
        raise TVError("Port must be between 1 and 65535")
    use_tls = port in TLS_PORTS
    ctx = None
    if use_tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port, ssl=ctx, server_hostname=ip if ctx else None), 4)
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as err:
        raise TVError(f"Couldn't connect to {ip}:{port} ({type(err).__name__})") from err
    data = b""
    sent_http = False
    try:
        try:
            data = await asyncio.wait_for(reader.read(1024), 2)
        except asyncio.TimeoutError:
            data = b""
        if not data:
            # Quiet service: ask politely as a web client.
            # GET rather than HEAD: some routers silently ignore HEAD. Only the headers are kept.
            writer.write(f"GET / HTTP/1.0\r\nHost: {ip}\r\nUser-Agent: TVCommander-admin\r\n\r\n".encode())
            await writer.drain()
            sent_http = True
            try:
                data = await asyncio.wait_for(reader.read(4096), 3)
            except asyncio.TimeoutError:
                data = b""
            data = re.split(rb"\r?\n\r?\n", data, maxsplit=1)[0]
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, ssl.SSLError):
            pass
    text = _printable(data)
    server = re.search(r"(?im)^server:[ \t]*([^\r\n]+)", text)
    return {"tool": "banner", "target": host, "ip": ip, "port": port, "tls": use_tls,
            "probe": "HTTP request (headers shown)" if sent_http else "listened for a greeting",
            "server": server.group(1).strip() if server else None,
            "banner": text[:1500] or "(the service sent nothing back)"}


def describe_cert(der: bytes) -> dict[str, Any]:
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID, NameOID

    cert = x509.load_der_x509_certificate(der)

    def name(n: x509.Name) -> str:
        cn = n.get_attributes_for_oid(NameOID.COMMON_NAME)
        return cn[0].value if cn else n.rfc4514_string()

    try:
        sans = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        alt = [str(v) for v in sans.get_values_for_type(x509.DNSName)] + \
              [str(v) for v in sans.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        alt = []
    not_before = cert.not_valid_before_utc
    not_after = cert.not_valid_after_utc
    now = datetime.now(timezone.utc)
    return {
        "subject": name(cert.subject), "issuer": name(cert.issuer),
        "self_signed": cert.subject == cert.issuer,
        "valid_from": not_before.isoformat(), "valid_until": not_after.isoformat(),
        "days_left": (not_after - now).days, "expired": now > not_after,
        "alt_names": alt, "serial": format(cert.serial_number, "x"),
        "signature": cert.signature_hash_algorithm.name if cert.signature_hash_algorithm else None,
        "key_bits": getattr(cert.public_key(), "key_size", None),
        "sha256": hashlib.sha256(der).hexdigest(),
    }


async def tls_check(host: str, port: int = 443) -> dict[str, Any]:
    ip = await local_target(host)
    port = int(port)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port, ssl=ctx, server_hostname=None), 5)
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as err:
        raise TVError(f"No TLS (HTTPS) service at {ip}:{port} ({type(err).__name__})") from err
    try:
        sslobj = writer.get_extra_info("ssl_object")
        der = sslobj.getpeercert(binary_form=True)
        version, cipher = sslobj.version(), (sslobj.cipher() or [None])[0]
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, ssl.SSLError):
            pass
    if not der:
        raise TVError("The service didn't send a certificate")
    cert = describe_cert(der)
    notes = []
    if cert["expired"]:
        notes.append("The certificate has expired.")
    elif cert["days_left"] < 30:
        notes.append(f"The certificate expires in {cert['days_left']} days.")
    if cert["self_signed"]:
        notes.append("Self-signed (normal for routers, TVs and printers; browsers will warn).")
    if version in ("TLSv1", "TLSv1.1", "SSLv3"):
        notes.append(f"{version} is outdated; update the device's firmware if you can.")
    if cert["key_bits"] and cert["key_bits"] < 2048 and cert["signature"] not in (None,):
        notes.append(f"Weak {cert['key_bits']}-bit key.")
    return {"tool": "tls", "target": host, "ip": ip, "port": port, "protocol": version, "cipher": cipher,
            "certificate": cert, "notes": notes}


# --------------------------------------------------------------------------- Wake-on-LAN / ARP
async def wake(mac: str, host: str | None = None) -> dict[str, Any]:
    norm = normalize_mac(mac)
    if not norm:
        raise TVError("That doesn't look like a MAC address (aa:bb:cc:dd:ee:ff)")
    target = None
    if host:
        target = await _resolve(host)
    await wake_on_lan(norm, target)
    return {"tool": "wol", "mac": norm, "host": target, "sent": True}


async def arp_check() -> dict[str, Any]:
    entries = await arp_table()
    gateway = await asyncio.to_thread(default_gateway)
    return {"tool": "arp", "gateway": gateway, "entries": entries, "findings": analyze_arp(entries, gateway)}


TOOLS = {"ping", "traceroute", "dns", "ports", "banner", "tls", "wol", "arp"}


def _number(value: Any, default: int, name: str) -> int:
    if value in (None, ""):
        return default
    try:
        return int(str(value).strip())
    except ValueError as err:
        raise TVError(f"{name} must be a number") from err


async def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    host = str(args.get("host") or "")
    if name == "ping":
        return await ping(host, _number(args.get("count"), 4, "Count"))
    if name == "traceroute":
        return await traceroute(host)
    if name == "dns":
        return await dns_lookup(host)
    if name == "ports":
        return await port_scan(host, args.get("ports"))
    if name == "banner":
        return await banner(host, _number(args.get("port"), 80, "Port"))
    if name == "tls":
        return await tls_check(host, _number(args.get("port"), 443, "Port"))
    if name == "wol":
        return await wake(str(args.get("mac") or ""), host or None)
    if name == "arp":
        return await arp_check()
    raise TVError(f"Unknown tool {name}")
