"""PlayStation Device Discovery Protocol (DDP): status queries over UDP, no login needed.

A PS5 listens on UDP 9302 (a PS4 on 987) and answers "SRCH" queries with an HTTP-like reply:

    HTTP/1.1 620 Server Standby          (200 Ok when on)
    host-type:PS5
    host-name:PS5-569
    host-id:...
    system-version:14230000
    running-app-name:...                 (only when a game or app is open)

Observed on a real PS5: it only answers queries sent *from* UDP port 9303.
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from typing import Any

PS5_PORT = 9302
PS4_PORT = 987
CLIENT_PORT = 9303
VERSIONS = {PS5_PORT: "00030010", PS4_PORT: "00020020"}
STATUS = {200: "on", 620: "standby"}

_sock_lock = threading.Lock()  # one socket on port 9303 at a time


def search_message(port: int = PS5_PORT) -> bytes:
    return f"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:{VERSIONS[port]}\n".encode()


def parse_reply(data: bytes) -> dict[str, Any] | None:
    """Parse a DDP reply into {'code', 'status', 'power', header: value...}."""
    lines = data.decode("utf-8", errors="replace").splitlines()
    if not lines or not lines[0].startswith("HTTP/1.1 "):
        return None
    parts = lines[0].split(" ", 2)
    try:
        code = int(parts[1])
    except (IndexError, ValueError):
        return None
    out: dict[str, Any] = {"code": code, "status": parts[2] if len(parts) > 2 else "",
                           "power": STATUS.get(code, "unknown")}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            out[key.strip().lower()] = value.strip()
    return out


def _query_blocking(targets: list[tuple[str, int]], timeout: float, broadcast: bool) -> dict[str, dict[str, Any]]:
    with _sock_lock:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            try:
                sock.bind(("0.0.0.0", CLIENT_PORT))
            except OSError:
                sock.bind(("0.0.0.0", 0))  # port busy (another app): PS4s still answer
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1 if broadcast else 0)
            sock.settimeout(0.25)
            found: dict[str, dict[str, Any]] = {}
            deadline = time.monotonic() + timeout
            next_send = 0.0
            while time.monotonic() < deadline:
                if time.monotonic() >= next_send:  # resend: UDP can be dropped
                    for host, port in targets:
                        try:
                            sock.sendto(search_message(port), (host, port))
                        except OSError:
                            pass
                    next_send = time.monotonic() + 0.5
                try:
                    data, addr = sock.recvfrom(4096)
                except (socket.timeout, OSError):
                    if not broadcast and len(found) >= len({h for h, _ in targets}):
                        break
                    continue
                reply = parse_reply(data)
                if reply:
                    reply["host"] = addr[0]
                    found[addr[0]] = reply
                    if not broadcast and len(found) >= len({h for h, _ in targets}):
                        break
            return found
        finally:
            sock.close()


async def query(host: str, timeout: float = 1.5) -> dict[str, Any] | None:
    """Status of one console, or None if it doesn't answer (off, or Remote Play disabled)."""
    found = await asyncio.to_thread(_query_blocking, [(host, PS5_PORT), (host, PS4_PORT)], timeout, False)
    return found.get(host)


async def discover(timeout: float = 2.0, host: str | None = None) -> dict[str, dict[str, Any]]:
    """{ip: reply} for every PlayStation on the network (or just `host`)."""
    if host:
        reply = await query(host, timeout)
        return {host: reply} if reply else {}
    # 255.255.255.255 leaves through just one adapter (on a PC with VirtualBox or VPN adapters,
    # often the wrong one), so also send to each local network's own broadcast address.
    from ..netutil import local_ipv4_addresses

    addresses = {"255.255.255.255"} | {ip.rsplit(".", 1)[0] + ".255" for ip in local_ipv4_addresses()}
    targets = [(a, port) for a in sorted(addresses) for port in (PS5_PORT, PS4_PORT)]
    return await asyncio.to_thread(_query_blocking, targets, timeout, True)
