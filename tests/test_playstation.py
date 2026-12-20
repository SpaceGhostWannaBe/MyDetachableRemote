"""PS5 Remote Play pieces (pairing, wake, rest mode, PSN account ID) against a simulated console.

Run:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("TVCOMMANDER_HOME", tempfile.mkdtemp(prefix="tvc-test-"))

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

from tvcommander.config import Store  # noqa: E402
from tvcommander.drivers import Context, TVError, remoteplay as rp  # noqa: E402
from tvcommander.drivers.playstation import PlayStationDriver  # noqa: E402

REGIST_KEY = "3132333435363738"  # what a PS5 returns: hex of the ASCII hex "12345678"
RP_KEY = "00112233445566778899aabbccddeeff"


class PureFunctionTests(unittest.TestCase):
    def test_account_id_and_redirect(self):
        self.assertEqual(rp.account_id_from_user_id("1"), base64.b64encode(b"\x01" + bytes(7)).decode())
        url = rp.REDIRECT_URL + "?code=AbC123&cid=x"
        self.assertEqual(rp.code_from_redirect(url), "AbC123")
        with self.assertRaises(TVError):
            rp.code_from_redirect("https://evil.example/redirect?code=x")
        with self.assertRaises(TVError):
            rp.code_from_redirect(rp.REDIRECT_URL + "?error=denied")

    def test_cipher_counters(self):
        a, b = rp.SessionCipher(bytes(16), bytes(16)), rp.SessionCipher(bytes(16), bytes(16))
        first, second = a.encrypt(b"same text"), a.encrypt(b"same text")
        self.assertNotEqual(first, second)  # a fresh IV per message
        self.assertEqual((b.decrypt(first), b.decrypt(second)), (b"same text", b"same text"))

    def test_regist_request_layout(self):
        nonce = bytes(range(16))
        cipher, request = rp.regist_request("ACCOUNT==", "12345678", nonce)
        head, body = request.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(b"POST /sie/ps5/rp/sess/rgst HTTP/1.1\r\n HTTP/1.1\r\n"))
        self.assertIn(f"Content-Length: {len(body)}".encode(), head)
        key1 = rp.regist_key1(nonce)
        self.assertEqual(body[199:207], key1[8:])
        self.assertEqual(body[401:409], key1[:8])
        self.assertEqual(body[:199], b"A" * 199)
        # The console decrypts the rest with the same key0 (from the PIN) and nonce.
        console = rp.SessionCipher(rp.regist_key0(12345678), nonce)
        self.assertEqual(console.decrypt(body[480:]),
                         f"Client-Type: {rp.CLIENT_TYPE}\r\nNp-AccountId: ACCOUNT==\r\n".encode())
        with self.assertRaises(TVError):
            rp.regist_request("ACCOUNT==", "1234")

    def test_pin_goes_into_the_last_four_key_bytes(self):
        k = rp.regist_key0(0x01020304)
        self.assertEqual(k[:12], rp.REG0[:12])
        self.assertEqual(bytes(a ^ b for a, b in zip(k[12:], rp.REG0[12:])), bytes([1, 2, 3, 4]))

    def test_regist_reply(self):
        nonce = bytes(16)
        cipher, _ = rp.regist_request("A", "00000000", nonce)
        console = rp.SessionCipher(rp.regist_key0(0), nonce)
        body = console.encrypt(f"AP-Ssid: x\r\nPS5-RegistKey: {REGIST_KEY}\r\nRP-Key: {RP_KEY}\r\n".encode())
        info = rp.parse_regist_reply(cipher, b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n" + body)
        self.assertEqual((info["PS5-RegistKey"], info["RP-Key"]), (REGIST_KEY, RP_KEY))
        with self.assertRaises(TVError):
            rp.parse_regist_reply(cipher, b"HTTP/1.1 403 Forbidden\r\n\r\n")

    def test_wake_message(self):
        self.assertEqual(rp.wake_credential(REGIST_KEY), str(0x12345678))
        msg = rp.wake_message(REGIST_KEY).decode()
        self.assertTrue(msg.startswith("WAKEUP * HTTP/1.1\nuser-credential:305419896\n"))
        self.assertTrue(msg.endswith("device-discovery-protocol-version:00030010\n"))


class FakePS5:
    """Just enough of a PS5's Remote Play server for pairing and rest mode."""

    def __init__(self):
        self.nonce = os.urandom(16)
        self.got_standby = asyncio.Event()
        self.auth_ok = False
        self.headers_seen = {}

    async def handle(self, reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        first = head.split(b"\r\n", 1)[0]
        if b"/rp/sess/rgst" in first:
            length = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
            body = await reader.readexactly(length)
            nonce = self._nonce_from_payload(body)
            reply = rp.SessionCipher(rp.regist_key0(87654321), nonce).encrypt(
                f"PS5-RegistKey: {REGIST_KEY}\r\nRP-Key: {RP_KEY}\r\nPS5-Nickname: PS5-569\r\n".encode())
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + reply)
            await writer.drain()
            writer.close()
            return
        hdrs = {k.strip().lower(): v.strip() for k, v in
                (l.split(":", 1) for l in head.decode().split("\r\n")[1:] if ":" in l)}
        if b"/rp/sess/init" in first:
            self.headers_seen["init"] = hdrs
            writer.write(b"HTTP/1.1 200 OK\r\nRP-Nonce: " + base64.b64encode(self.nonce) + b"\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        # /rp/sess/ctrl: derive the same keys the client derives and check its encrypted headers.
        self.headers_seen["ctrl"] = hdrs
        aes_key, rp_nonce = rp.session_keys(self.nonce, bytes.fromhex(RP_KEY))
        mine = rp.SessionCipher(aes_key, rp_nonce)
        self.auth_ok = mine.decrypt(base64.b64decode(hdrs["rp-auth"])) == bytes.fromhex(REGIST_KEY) + bytes(8)
        server_type = mine.encrypt((2).to_bytes(4, "little"))  # PS5
        writer.write(b"HTTP/1.1 200 OK\r\nRP-Server-Type: " + base64.b64encode(server_type) + b"\r\n\r\n")
        # A heartbeat, then the session ID.
        writer.write(struct.pack("!IHxx", 0, rp.MSG_HEARTBEAT_REQUEST))
        sid = mine.encrypt(b"\x00\x00SESSION-ID-123")
        writer.write(struct.pack("!IHxx", len(sid), rp.MSG_SESSION_ID) + sid)
        await writer.drain()
        while True:
            head = await reader.readexactly(8)
            length, msg_type = struct.unpack("!IH", head[:6])
            if length:
                await reader.readexactly(length)
            if msg_type == rp.MSG_STANDBY:
                self.got_standby.set()
                writer.close()
                return

    @staticmethod
    def _nonce_from_payload(body: bytes) -> bytes:
        # Recover the client's nonce from key1 (the console knows REG1 too).
        key1 = body[401:409] + body[199:207]
        return bytes(((key1[i] + 45 - i) % 256) ^ rp.REG1[i] for i in range(16))


def _port_free(port: int, kind=socket.SOCK_STREAM) -> bool:
    with socket.socket(socket.AF_INET, kind) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if not (_port_free(rp.RP_PORT) and _port_free(rp.RP_PORT, socket.SOCK_DGRAM)):
            self.skipTest("port 9295 is in use on this machine")
        self.fake = FakePS5()
        self.server = await asyncio.start_server(self.fake.handle, "127.0.0.1", rp.RP_PORT)

        class Link(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.t = transport

            def datagram_received(self, data, addr):
                if data == b"SRC3":
                    self.t.sendto(b"RES3", addr)

        self.udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            Link, local_addr=("127.0.0.1", rp.RP_PORT))

    async def asyncTearDown(self):
        self.server.close()
        self.udp.close()

    async def test_register(self):
        info = await rp.register("127.0.0.1", "ACCOUNT==", "87654321")
        self.assertEqual((info["regist_key"], info["rp_key"]), (REGIST_KEY, RP_KEY))

    async def test_standby(self):
        await rp.standby("127.0.0.1", REGIST_KEY, RP_KEY)
        self.assertTrue(self.fake.got_standby.is_set())
        self.assertTrue(self.fake.auth_ok, "the console couldn't decrypt RP-Auth to the pairing key")
        self.assertEqual(self.fake.headers_seen["init"]["rp-registkey"], REGIST_KEY)
        self.assertEqual(self.fake.headers_seen["ctrl"]["rp-version"], "1.0")

    async def test_driver_link_and_rest_mode(self):
        store = Store()
        rec = {"id": "ps5", "host": "127.0.0.1", "protocols": {"playstation": {"console": "PS5"}}, "credentials": {}}
        store.devices["ps5"] = rec
        async with aiohttp.ClientSession() as session:
            d = PlayStationDriver(rec, Context(store, session, lambda _id: None, store.dir))
            self.assertFalse(d.supports("power_off"))  # status only until linked
            with mock.patch.object(rp, "fetch_account_id", mock.AsyncMock(return_value="ACCOUNT==")):
                await d.pair_finish(json.dumps({"redirect_url": rp.REDIRECT_URL + "?code=abc", "pin": "87654321"}))
            self.assertEqual(d.creds["account_id"], "ACCOUNT==")
            self.assertTrue(d.supports("power_off"))
            self.assertTrue(d.describe()["paired"])
            d.state = {"power": "on"}
            await d.power(False)
            self.assertTrue(self.fake.got_standby.is_set())
            self.assertEqual(d.state["power"], "standby")


class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_account_id_from_sony(self):
        seen = {}

        async def token(request):
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = await request.text()
            return web.json_response({"access_token": "TOKEN"})

        async def info(request):
            return web.json_response({"user_id": "1234567890"})

        app = web.Application()
        app.router.add_post("/token", token)
        app.router.add_get("/token/TOKEN", info)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with mock.patch.object(rp, "TOKEN_URL", f"http://127.0.0.1:{port}/token"):
                async with aiohttp.ClientSession() as s:
                    acc = await rp.fetch_account_id(s, rp.REDIRECT_URL + "?code=XYZ")
        finally:
            await runner.cleanup()
        self.assertEqual(acc, rp.account_id_from_user_id("1234567890"))
        self.assertIn("code=XYZ", seen["body"])
        self.assertTrue(seen["auth"].startswith("Basic "))


if __name__ == "__main__":
    unittest.main()
