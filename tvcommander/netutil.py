"""Small network helpers: port probes, MAC lookup, Wake-on-LAN, local addresses."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import subprocess
import sys

MAC_RE = re.compile(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")


def normalize_mac(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"[^0-9a-fA-F]", "", value)
    if len(digits) != 12 or digits in ("000000000000", "ffffffffffff"):
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2)).lower()


async def tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    """True if something accepts TCP connections on host:port."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True


async def open_ports(host: str, ports: list[int], timeout: float = 1.0) -> set[int]:
    results = await asyncio.gather(*(tcp_open(host, p, timeout) for p in ports))
    return {p for p, ok in zip(ports, results) if ok}


def _arp_output() -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    for cmd in (["arp", "-a"], ["ip", "neigh"], ["arp", "-an"]):
        try:
            return subprocess.run(
                cmd, capture_output=True, text=True, timeout=4, creationflags=flags
            ).stdout
        except (OSError, subprocess.SubprocessError):
            continue
    return ""


async def lookup_mac(ip: str) -> str | None:
    """Find a host's MAC address in the OS neighbour (ARP) table."""
    await tcp_open(ip, 9, 0.3)  # nudge the OS into resolving the address
    output = await asyncio.to_thread(_arp_output)
    for line in output.splitlines():
        if re.search(rf"(^|[\s(]){re.escape(ip)}([\s)]|$)", line):
            match = MAC_RE.search(line)
            if match:
                return normalize_mac(match.group(0))
    return None


def local_ipv4_addresses() -> list[str]:
    """IPv4 addresses of this machine (excluding loopback), default route first."""
    addresses: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packet is sent; just picks the default route
            addresses.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if addr not in addresses and not addr.startswith("127."):
                addresses.append(addr)
    except OSError:
        pass
    return addresses


def local_ip_for(host: str) -> str:
    """This machine's address on the route to host (what a TV should use to reach us)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 9))  # no packet is sent
            return s.getsockname()[0]
    except OSError:
        return primary_ipv4()


def primary_ipv4() -> str:
    addrs = local_ipv4_addresses()
    return addrs[0] if addrs else "127.0.0.1"


async def wake_on_lan(mac: str, host: str | None = None) -> None:
    """Send a magic packet to the MAC (broadcast + directed broadcast for the TV's /24)."""
    norm = normalize_mac(mac)
    if not norm:
        raise ValueError("Invalid MAC address")
    payload = b"\xff" * 6 + bytes.fromhex(norm.replace(":", "")) * 16
    targets = {"255.255.255.255"}
    if host:
        try:
            net = ipaddress.ip_network(f"{host}/24", strict=False)
            targets.add(str(net.broadcast_address))
        except ValueError:
            pass

    def send() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for _ in range(3):
                for target in targets:
                    for port in (9, 7):
                        try:
                            sock.sendto(payload, (target, port))
                        except OSError:
                            pass

    await asyncio.to_thread(send)
