"""Offline tests for the admin panel: network scan, tools, TV health, report and API.

Run:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("TVCOMMANDER_HOME", tempfile.mkdtemp(prefix="tvc-test-"))

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from tvcommander import netscan, nettools  # noqa: E402
from tvcommander.admin import Admin  # noqa: E402
from tvcommander.config import Store  # noqa: E402
from tvcommander.drivers import TVError  # noqa: E402
from tvcommander.manager import TV, Manager  # noqa: E402
from tvcommander.server import create_app  # noqa: E402

WINDOWS_ARP = """
Interface: 192.168.1.254 --- 0x13
  Internet Address      Physical Address      Type
  192.168.1.1           5c-53-c3-6b-f9-e9     dynamic
  192.168.1.29          64-75-da-52-c1-e2     dynamic
  192.168.1.50          5c-53-c3-6b-f9-e9     dynamic
  192.168.1.77          a2-11-22-33-44-55     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
"""
LINUX_ARP = """
192.168.1.1 dev wlan0 lladdr 5c:53:c3:6b:f9:e9 REACHABLE
192.168.1.9 dev wlan0  FAILED
192.168.1.29 dev wlan0 lladdr 64:75:da:52:c1:e2 STALE
"""
PING_WIN = """
Pinging 192.168.1.1 with 32 bytes of data:
Reply from 192.168.1.1: bytes=32 time=2ms TTL=64
Reply from 192.168.1.1: bytes=32 time<1ms TTL=64
Request timed out.
Reply from 192.168.1.1: bytes=32 time=4ms TTL=64
"""
TRACERT_WIN = """
Tracing route to 8.8.8.8 over a maximum of 20 hops

  1     2 ms     1 ms     1 ms  192.168.1.1
  2     *        *        *     Request timed out.
  3    12 ms    11 ms    13 ms  10.20.30.1

Trace complete.
"""


class ParsingTests(unittest.TestCase):
    def test_arp_windows_and_linux(self):
        win = netscan.parse_arp(WINDOWS_ARP)
        self.assertEqual([e["ip"] for e in win], ["192.168.1.1", "192.168.1.29", "192.168.1.50", "192.168.1.77"])
        self.assertEqual(win[0]["mac"], "5c:53:c3:6b:f9:e9")
        self.assertTrue(win[3]["private_mac"])
        self.assertFalse(win[1]["private_mac"])
        lin = netscan.parse_arp(LINUX_ARP)
        self.assertEqual([e["ip"] for e in lin], ["192.168.1.1", "192.168.1.29"])

    def test_dot255_host_kept_on_large_networks(self):
        # On a /23, 192.168.0.255 is a real device; only the ff:ff:ff:ff:ff:ff broadcast entry goes.
        entries = netscan.parse_arp("  192.168.0.255   aa-bb-cc-dd-ee-01   dynamic\n"
                                    "  192.168.1.255   ff-ff-ff-ff-ff-ff   static\n")
        self.assertEqual([e["ip"] for e in entries], ["192.168.0.255"])

    def test_arp_spoofing_detected(self):
        findings = netscan.analyze_arp(netscan.parse_arp(WINDOWS_ARP), "192.168.1.1")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "high")
        self.assertIn("192.168.1.50", findings[0]["detail"])
        # Same MAC on two non-router addresses is just informational.
        info = netscan.analyze_arp(netscan.parse_arp(WINDOWS_ARP), "192.168.1.254")
        self.assertEqual(info[0]["severity"], "info")

    def test_ping_and_traceroute(self):
        stats = nettools.parse_ping(PING_WIN)
        self.assertEqual(stats["replies"], 3)
        self.assertEqual((stats["min_ms"], stats["max_ms"]), (1.0, 4.0))
        hops = nettools.parse_traceroute(TRACERT_WIN)
        self.assertEqual([h["ip"] for h in hops], ["192.168.1.1", None, "10.20.30.1"])
        self.assertEqual(hops[2]["ms"], 12.0)

    def test_port_specs(self):
        self.assertEqual(nettools.parse_ports("22, 80,8000-8002"), [22, 80, 8000, 8001, 8002])
        self.assertEqual(nettools.parse_ports(""), sorted(netscan.COMMON_PORTS))
        for bad in ("abc", "0-5", "1-70000", "1-5000"):
            with self.assertRaises(TVError):
                nettools.parse_ports(bad)

    def test_host_names_are_validated(self):
        for bad in ("-n 5 x", "a b", "x;rm", "", "a..b"):
            with self.assertRaises(TVError):
                nettools._check_name(bad)
        self.assertEqual(nettools._check_name("router.local"), "router.local")

    def test_classify_and_security_notes(self):
        def host(ip, ports, mac=None, **kw):
            h = {"ip": ip, "mac": mac, "ports": ports, "names": [], "services": [], "private_mac": netscan.mac_is_private(mac)}
            h.update(kw)
            netscan.classify(h, "192.168.1.1", {"192.168.1.254"}, {"192.168.1.29": {"id": "tv-1", "name": "LG"}})
            return h

        self.assertEqual(host("192.168.1.1", [80, 53], upnp_types=["urn:schemas-upnp-org:device:InternetGatewayDevice:1"])["kind"], "router")
        router = host("192.168.1.1", [80, 53], upnp_types=["urn:schemas-upnp-org:device:InternetGatewayDevice:1"])
        self.assertEqual({n["title"] for n in router["notes"]}, {"UPnP is on in the router", "Router settings page has no HTTPS"})
        self.assertEqual(host("192.168.1.29", [3000, 3001])["known_tv_id"], "tv-1")
        roku = host("192.168.1.40", [8060])
        self.assertTrue(roku["can_add_tv"])
        fire = host("192.168.1.41", [5555, 23])
        self.assertEqual([n["severity"] for n in fire["notes"]], ["high", "high"])
        self.assertEqual(host("192.168.1.42", [631, 9100])["kind"], "printer")
        self.assertEqual(host("192.168.1.43", [], mac="a2:00:00:00:00:01")["kind"], "phone")
        self.assertEqual(host("192.168.1.254", [445, 3389])["notes"], [])  # this PC: RDP not flagged


class FakeKeyDriver:
    """Stand-in driver so TV.run's statistics can be checked."""
    key, label, caps = "roku", "Roku", {"keys"}

    def __init__(self, fail: bool):
        self.fail = fail
        self.status, self.error, self.state = "ready", None, {}

    def supports(self, cap): return cap in self.caps
    def is_paired(self): return True
    def supported_keys(self): return {"UP"}
    def describe(self): return {"key": self.key, "label": self.label, "paired": True, "status": "ready", "error": None}

    async def send_key(self, key):
        if self.fail:
            raise TVError("TV said no")


class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_command_stats(self):
        store = Store()
        rec = {"id": "tv-h", "host": "192.168.1.5", "name": "Den", "protocols": {}, "credentials": {"x": {"secret": "k"}}}
        tv = TV(rec, mock.Mock())
        tv.drivers["roku"] = FakeKeyDriver(fail=False)
        await tv.do("key", "UP")
        await tv.do("key", "UP")
        tv.drivers["roku"].fail = True
        with self.assertRaises(TVError):
            await tv.do("key", "UP")
        h = tv.health()
        self.assertEqual((h["commands"]["ok"], h["commands"]["failed"]), (2, 1))
        self.assertEqual(h["commands"]["success_pct"], 67)
        self.assertEqual(h["commands"]["last_error"]["message"], "TV said no")
        self.assertEqual(h["connections"][0]["stats"]["failed"], 1)
        self.assertNotIn("credentials", str(h))
        self.assertNotIn("secret", str(h))
        del store


async def _listen(handler, tls_ctx=None):
    server = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=tls_ctx)
    return server, server.sockets[0].getsockname()[1]


def _self_signed(tmp: Path) -> ssl.SSLContext:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-router")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(42).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=10))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("router.local")]), critical=False)
            .sign(key, hashes.SHA256()))
    (tmp / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "k.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
    return ctx


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_addresses_are_refused_for_probes(self):
        for tool in (nettools.port_scan("8.8.8.8"), nettools.banner("1.1.1.1", 80), nettools.tls_check("9.9.9.9")):
            with self.assertRaisesRegex(TVError, "isn't on your local network"):
                await tool

    async def test_port_scan_banner_and_tls(self):
        async def greet(reader, writer):
            writer.write(b"SSH-2.0-TestSSH_1.0\r\n")
            await writer.drain()
            writer.close()

        async def web(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
            except asyncio.IncompleteReadError:  # the port scan connects and hangs up
                writer.close()
                return
            writer.write(b"HTTP/1.0 200 OK\r\nServer: TinyWeb/2.1\r\n\r\n")
            await writer.drain()
            writer.close()

        tmp = Path(tempfile.mkdtemp())
        s1, p1 = await _listen(greet)
        s2, p2 = await _listen(web)
        s3, p3 = await _listen(web, _self_signed(tmp))
        try:
            scan = await nettools.port_scan("127.0.0.1", f"{p1},{p2}")
            self.assertEqual([o["port"] for o in scan["open"]], sorted([p1, p2]))
            b1 = await nettools.banner("127.0.0.1", p1)
            self.assertIn("SSH-2.0-TestSSH_1.0", b1["banner"])
            b2 = await nettools.banner("127.0.0.1", p2)
            self.assertEqual(b2["server"], "TinyWeb/2.1")
            self.assertEqual(b2["probe"], "HTTP request (headers shown)")
            tls = await nettools.tls_check("127.0.0.1", p3)
            self.assertEqual(tls["certificate"]["subject"], "test-router")
            self.assertTrue(tls["certificate"]["self_signed"])
            self.assertIn("router.local", tls["certificate"]["alt_names"])
            self.assertLessEqual(tls["certificate"]["days_left"], 10)
            self.assertTrue(any("expires in" in n for n in tls["notes"]))
        finally:
            for s in (s1, s2, s3):
                s.close()

    async def test_dns_and_wol(self):
        r = await nettools.dns_lookup("localhost")
        self.assertTrue(any(ipaddress.ip_address(a).is_loopback for a in r["addresses"]))
        with self.assertRaises(TVError):
            await nettools.wake("not-a-mac")
        with mock.patch("tvcommander.nettools.wake_on_lan") as wol:
            r = await nettools.wake("AA-BB-CC-DD-EE-FF", "127.0.0.1")
        self.assertEqual(r["mac"], "aa:bb:cc:dd:ee:ff")
        wol.assert_called_once()


class ScanTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_scan_with_simulated_network(self):
        async def web(reader, writer):
            writer.close()

        server, port = await _listen(web)
        info = {"hostname": "pc", "gateway": "127.0.0.2", "primary_ip": "127.0.0.1",
                "interfaces": [{"name": "Test", "ip": "127.0.0.1", "prefix": 29, "network": "127.0.0.0/29"}]}
        arp = [{"ip": "127.0.0.2", "mac": "5c:53:c3:6b:f9:e9", "type": "dynamic", "private_mac": False},
               {"ip": "127.0.0.3", "mac": "64:75:da:52:c1:e2", "type": "dynamic", "private_mac": False},
               {"ip": "127.0.0.4", "mac": "5c:53:c3:6b:f9:e9", "type": "dynamic", "private_mac": False}]

        async def ssdp(_session, timeout=3.0):
            return {"127.0.0.3": {"server": "WebOS/1.5", "name": "[LG] webOS TV", "manufacturer": "LG Electronics",
                                  "model": "55UA7500", "types": []}}

        async def mdns(timeout=3.0):
            return {"127.0.0.5": {"names": ["Kitchen speaker"], "services": ["Google Cast"], "hostname": None, "model": "Google Home"}}

        events = []
        try:
            with mock.patch.object(netscan, "network_info", return_value=info), \
                 mock.patch.object(netscan, "_nudge"), \
                 mock.patch.object(netscan, "arp_table", mock.AsyncMock(return_value=arp)), \
                 mock.patch.object(netscan, "ssdp_details", ssdp), mock.patch.object(netscan, "mdns_names", mdns), \
                 mock.patch.object(netscan, "reverse_dns", mock.AsyncMock(return_value=None)), \
                 mock.patch.dict(netscan.COMMON_PORTS, {port: "Test web"}, clear=True):
                first = await netscan.run_scan(None, None, {"64:75:da:52:c1:e2": {"id": "tv-lg", "name": "LG"}},
                                               lambda *a: events.append(a))
                arp.pop()  # 127.0.0.4 leaves
                second = await netscan.run_scan(None, None, {}, previous=first)
        finally:
            server.close()
        hosts = {h["ip"]: h for h in first["hosts"]}
        self.assertEqual(sorted(hosts), ["127.0.0.1", "127.0.0.2", "127.0.0.3", "127.0.0.4", "127.0.0.5"])
        self.assertEqual(hosts["127.0.0.1"]["kind"], "this_pc")
        self.assertEqual(hosts["127.0.0.1"]["ports"], [port])  # every 127.x answers locally on Windows? only .1 listens
        self.assertEqual(hosts["127.0.0.2"]["kind"], "router")
        self.assertEqual(hosts["127.0.0.3"]["known_tv_id"], "tv-lg")
        self.assertEqual(hosts["127.0.0.3"]["name"], "[LG] webOS TV")
        self.assertEqual(hosts["127.0.0.5"]["kind"], "cast")
        self.assertEqual(first["summary"]["high"], 1)  # router MAC shared with .4 = ARP spoofing
        self.assertTrue(any(e[0] == "Checking services" for e in events))
        self.assertEqual(second["summary"]["gone"], 1)
        self.assertEqual(second["gone"][0]["ip"], "127.0.0.4")
        self.assertEqual(second["summary"]["high"], 0)
        text = Admin.report_text({"generated": 0, "overview": {
            "app": {"name": "TV Commander", "version": "1", "python": "3", "os": "x", "started": 0, "data_dir": "d",
                    "lan_url": None},
            "network": {"hostname": "pc", "interfaces": info["interfaces"], "gateway": "127.0.0.2", "gateway_ms": 1.0},
            "tvs": {"online": 0, "total": 0}}, "tvs": [], "network_scan": first, "recent_problems": []})
        self.assertIn("Possible ARP spoofing", text)
        self.assertIn("127.0.0.3", text)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_endpoints(self):
        manager = Manager(Store())
        manager.start = mock.AsyncMock()
        import aiohttp
        manager.session = aiohttp.ClientSession()
        client = TestClient(TestServer(create_app(manager)))
        await client.start_server()
        try:
            r = await client.get("/api/admin/overview")
            self.assertEqual(r.status, 200)
            data = await r.json()
            self.assertIn("interfaces", data["network"])
            # Tools need the X-TVC header (blocks cross-site requests from web pages).
            r = await client.post("/api/admin/tools/dns", json={"host": "localhost"})
            self.assertEqual(r.status, 403)
            r = await client.post("/api/admin/tools/dns", json={"host": "localhost"}, headers={"X-TVC": "1"})
            self.assertEqual(r.status, 200)
            r = await client.post("/api/admin/tools/ports", json={"host": "8.8.8.8"}, headers={"X-TVC": "1"})
            self.assertEqual(r.status, 400)
            r = await client.post("/api/admin/tools/banner", json={"host": "127.0.0.1", "port": "https"},
                                  headers={"X-TVC": "1"})
            self.assertEqual(r.status, 400)
            self.assertIn("Port must be a number", (await r.json())["error"])
            r = await client.post("/api/admin/tools/nope", json={}, headers={"X-TVC": "1"})
            self.assertEqual(r.status, 404)
            r = await client.get("/api/admin/report.txt")
            self.assertEqual(r.status, 200)
            self.assertIn("TV Commander report", await r.text())
            r = await client.get("/api/admin/log")
            self.assertEqual(r.status, 200)
            r = await client.get("/api/admin/netscan/../../etc")
            self.assertEqual(r.status, 404)
        finally:
            await client.close()
            await manager.session.close()


class PhoneServerTests(unittest.IsolatedAsyncioTestCase):
    """The Android app listens on the network only so TVs can fetch clips and Plex streams."""

    async def test_media_only_lets_other_devices_fetch_media_and_nothing_else(self):
        from tvcommander.netutil import primary_ipv4
        ip = primary_ipv4()
        if ip.startswith("127."):
            self.skipTest("no network address to test from")
        import aiohttp
        manager = Manager(Store())
        manager.start = mock.AsyncMock()
        manager.session = aiohttp.ClientSession()
        client = TestClient(TestServer(create_app(manager, media_only=True), host=ip))
        await client.start_server()
        try:
            # The test client connects from this computer's network address, like a TV would.
            r = await client.get("/api/state")
            self.assertEqual(r.status, 403)
            r = await client.post("/api/scan", headers={"X-TVC": "1"})
            self.assertEqual(r.status, 403)
            r = await client.get("/api/tts/nothere.mp3")
            self.assertEqual(r.status, 404)  # reached the route: only the clip is missing
            r = await client.get("/plex/stream/nothere/video/:/transcode/universal/start.m3u8")
            self.assertEqual(r.status, 404)
        finally:
            await client.close()
            await manager.session.close()

    async def test_media_only_still_serves_this_device(self):
        import aiohttp
        manager = Manager(Store())
        manager.start = mock.AsyncMock()
        manager.session = aiohttp.ClientSession()
        client = TestClient(TestServer(create_app(manager, media_only=True)))
        await client.start_server()
        try:
            r = await client.get("/api/state")
            self.assertEqual(r.status, 200)
            r = await client.get("/api/info")
            self.assertEqual((await r.json())["platform"], "desktop")
        finally:
            await client.close()
            await manager.session.close()

    async def test_a_phone_voice_replaces_lemonade(self):
        from tvcommander import tts
        said = []

        async def phone_voice(text, voice):
            said.append((text, voice))
            return b"RIFF....WAVE"

        with mock.patch.object(tts, "_backend", None), mock.patch.object(tts, "_backend_format", "mp3"), \
                mock.patch.object(tts, "VOICES", list(tts.VOICES)), mock.patch.object(tts, "VOICE_IDS", set(tts.VOICE_IDS)):
            tts.use_backend(phone_voice, [("default", "Phone voice")], "wav")
            self.assertEqual(tts.clip_format(), "wav")
            self.assertEqual(await tts.synthesize(None, "  hello   there ", "af_heart"), b"RIFF....WAVE")
            self.assertEqual(said, [("hello there", "default")])
            with self.assertRaises(ValueError):
                tts.use_backend(phone_voice, [], "ogg")


if __name__ == "__main__":
    unittest.main()
