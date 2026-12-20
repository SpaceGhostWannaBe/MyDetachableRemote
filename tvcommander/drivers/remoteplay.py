"""PS5 Remote Play: PSN account ID, pairing (Link Device), wake-up and rest mode.

Protocol notes and sources: docs/playstation-remote-play.md. Only pairing, wake and rest mode
are implemented; no video streaming.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import socket
import struct
from urllib.parse import parse_qs, urlparse

import aiohttp
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

try:  # cryptography 43+: CFB lives with the legacy ("decrepit") modes
    from cryptography.hazmat.decrepit.ciphers.modes import CFB
except ImportError:  # pragma: no cover - older cryptography
    from cryptography.hazmat.primitives.ciphers.modes import CFB

from . import ddp
from .base import TVError

RP_PORT = 9295
RP_VERSION = "1.0"
USER_AGENT = "remoteplay Windows"
OS_TYPE = "Win10.0.0"
CLIENT_TYPE = "dabfa2ec873de5839bee8d3f4c0239c4282c07c25c6077a2931afcf0adc0d34f"

# ----------------------------------------------------------------- key material (PS5)
# Only the bytes the formulas read; checksums in docs/playstation-remote-play.md.
HMAC_KEY = bytes.fromhex("464687b349ca8ce859c5270f5d7a69d6")
REG0 = bytes.fromhex("d860e146bdb0bd94b460070bb14fe723")
REG1 = bytes.fromhex("a83761b527fc076e62433aa701958a85")
SES0 = bytes.fromhex(
    "7fae83204739b65b239b5ca537c4df592ab3fdb232863ce71a96149db1d9907288ace4147723049e30ec3f27e7c2b176"
    "a1ee5deac0b968eea261b9b469120990ff23bb189356ff48d8d371a1c361308354056b8d42560401d80be7830a66b294"
    "5217285ce510c77703ba5189736a2868b16778794c6eb197b3b77f54a7025535e7566bc33cee8931d5f1235cec453c55"
    "331720a07617233f76acb4cc075a6222589615c9f8197ba007b301c8fce0b6f430b6688750069854512b2e5715011f85"
    "bafa39eccfe812883083a62ad208d5aefb2f1383ce0a24cb427aa6266d52d69babca48539e31055d5078e50d2d877c83"
    "3fbc19ae901bce021d75d3d16fd1c2f048f0b337054dbe6927da04c233a345b17171e0f3cc8ba618886d1e2f3c6b6989"
    "e6c5f900ca329f2087d7ea1518bbe024450ce7c21abcccff6d3f1557941ca22561a2b1ef31a8a9021aa289f8ecee97f6"
    "9d95f3c75dcb12082c49e1d5936752a39ee54462eeebbea49a953db3693fda9af3e20b7255138b971258f44a5236c642"
    "6c78c98b44bc858093ba6ce3d23995c65814c5a2d9ef2d9d97f7ec55f72e4c0fe8b8348645fcf461934a7f2c3febd1ce"
    "c3d21cc10e4a44f774ce00694399bdb77d2b99ce223b2dc96f4d38874520c5671113e6e7866892930a71a55b9501ae09"
    "17d5d72f9e5686d1989c24a28284adee07facfea1be76dc1f38a0b214e6647a4"
)
SES1 = bytes.fromhex(
    "e134171df517dae11be60c7335d46b42f4b69372ae46405d263098f8c7beb72ccf797090c57af3b13d590859e141ae65"
    "1d37b5a78b198a50502da9894e6e7dbf2989b61132db0d7558e29a1a1b08662a309b97be9f0c1e4eff3ae20615ba579d"
    "4942db524bbbd9638f6d9d3bd7e349bcdc76ac59e6e356811d29f96548c37050d488bf3a7e0022b28a80fef9751ad1cc"
    "19076062dc4b996495eaf6ccfc97e57febfcdaf3423a43b0d224fe04d131477755bc0a759082a2182f12263192eb4738"
    "6e45e09983807402e304e67a64c9088af0993426a2a5c815e9916fd7c1c7e6c55d2c6b55bb5b44d1f8369b81193a4718"
    "d7aef2b8b1c1b7d6e89f6a68317dbef39ff2e237410986523faca4984e426c8164316bfdf8017514acb5182fefd5424d"
    "2d392c1124220fac65bfd6daef8200fb622c8dd8b6776e1a2aa534daad7564886cb018cec8ed825d4d1843895706fdc2"
    "5c82232b437f55ecf8fb23ed49921dcf3b6aad42071a765eda5a23441d2dc9ec61f29b4fb412334d6a86e2f0d94d457a"
    "098a95edd9862af2c6fd722f3d189f7fab504885710d68559196a28751daf84cb045bd9f988d5a504765686fc308784c"
    "90c256a96203d1bd7754706a96cebde057cbf44d2c8fb82cae4e314deeb950317530ffb1fcef2e0508283d448a4a03e3"
    "546913d59b68125b4acfa2b9509fc0cc1bcd10d79229651e028d084e68d370f7"
)
_CHECKSUMS = {
    "REG0": (REG0, "f2965cb8077d129d6761a197da313b631a14989d6da3153fa1edeecfa34d56de"),
    "REG1": (REG1, "2535d5e2e06e001f0135723f3cdc9364ce4dfd3fc2118f9fabd835ed731b9db3"),
    "SES0": (SES0, "5fa8c0190035851fca08dc71edee9f0ac7f3a165c190345608fcf864d5e6ae50"),
    "SES1": (SES1, "6b0abb2b8645a603fa069eaa4f167d390f43743ada89f8c772e2c73f49d74cf1"),
}
for _name, (_data, _sum) in _CHECKSUMS.items():
    if hashlib.sha256(_data).hexdigest() != _sum:
        raise RuntimeError(f"Remote Play key {_name} is corrupt")

# ----------------------------------------------------------------- PSN sign-in
CLIENT_ID = "ba495a24-818c-472b-b12d-ff231c1b5745"
CLIENT_SECRET = base64.b64decode("bXZhaVprUnNBc0kxSUJrWQ==").decode()
REDIRECT_URL = "https://remoteplay.dl.playstation.net/remoteplay/redirect"
TOKEN_URL = "https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/token"
LOGIN_URL = (
    "https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/authorize"
    "?service_entity=urn:service-entity:psn&response_type=code"
    f"&client_id={CLIENT_ID}&redirect_uri={REDIRECT_URL}"
    "&scope=psn:clientapp&request_locale=en_US&ui=pr&service_logo=ps&layout_type=popup"
    "&smcid=remoteplay&prompt=always&PlatformPrivacyWs1=minimal&no_captcha=true&"
)


def account_id_from_user_id(user_id: str | int) -> str:
    """The Np-AccountId Remote Play uses: base64 of the user id as 8-byte little-endian."""
    return base64.b64encode(int(user_id).to_bytes(8, "little")).decode()


def code_from_redirect(redirect_url: str) -> str:
    redirect_url = redirect_url.strip()
    if not redirect_url.startswith(REDIRECT_URL):
        raise TVError("Paste the whole address of the page you land on after signing in "
                      "(it starts with https://remoteplay.dl.playstation.net/remoteplay/redirect)")
    code = (parse_qs(urlparse(redirect_url).query).get("code") or [""])[0]
    if len(code) < 2:
        raise TVError("That address has no sign-in code. Sign in again and copy the new address.")
    return code


async def fetch_account_id(session: aiohttp.ClientSession, redirect_url: str) -> str:
    """Exchange the sign-in code for the account ID. The access token is used once and dropped."""
    code = code_from_redirect(redirect_url)
    basic = aiohttp.BasicAuth(CLIENT_ID, CLIENT_SECRET).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Authorization": basic}
    body = f"grant_type=authorization_code&code={code}&redirect_uri={REDIRECT_URL}&"
    timeout = aiohttp.ClientTimeout(total=10)
    async with session.post(TOKEN_URL, data=body.encode(), headers=headers, timeout=timeout) as r:
        if r.status != 200:
            raise TVError("Sony didn't accept the sign-in code (it expires after a minute or two). "
                          "Sign in again and paste the new address.")
        token = (await r.json()).get("access_token")
    async with session.get(f"{TOKEN_URL}/{token}", headers={"Authorization": basic}, timeout=timeout) as r:
        if r.status != 200:
            raise TVError("Couldn't read your PlayStation account from Sony")
        user_id = (await r.json()).get("user_id")
    if not user_id:
        raise TVError("Sony's reply didn't include an account ID")
    return account_id_from_user_id(user_id)


# ----------------------------------------------------------------- session cipher
class SessionCipher:
    """AES-128-CFB with a fresh IV per message: IV = HMAC-SHA256(HMAC_KEY, nonce + counter)[:16]."""

    def __init__(self, key: bytes, nonce: bytes) -> None:
        self.key, self.nonce = key, nonce
        self.enc_counter = 0
        self.dec_counter = 0

    def _iv(self, counter: int) -> bytes:
        return hmac.new(HMAC_KEY, self.nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()[:16]

    def _run(self, data: bytes, counter: int, encrypt: bool) -> bytes:
        cipher = Cipher(algorithms.AES(self.key), CFB(self._iv(counter)))
        op = cipher.encryptor() if encrypt else cipher.decryptor()
        return op.update(data) + op.finalize()

    def encrypt(self, data: bytes) -> bytes:
        out = self._run(data, self.enc_counter, True)
        self.enc_counter += 1
        return out

    def decrypt(self, data: bytes) -> bytes:
        out = self._run(data, self.dec_counter, False)
        self.dec_counter += 1
        return out


# ----------------------------------------------------------------- pairing
def regist_key0(pin: int) -> bytes:
    key = bytearray(REG0)
    for i, shift in enumerate((24, 16, 8, 0)):
        key[12 + i] ^= (pin >> shift) & 0xFF
    return bytes(key)


def regist_key1(nonce: bytes) -> bytes:
    return bytes(((nonce[i] ^ REG1[i]) - 45 + i) % 256 for i in range(16))


def regist_request(account_id: str, pin: str, nonce: bytes | None = None) -> tuple[SessionCipher, bytes]:
    """The registration POST (headers + body) and the cipher to decrypt the reply with."""
    if not (pin.isdigit() and len(pin) == 8):
        raise TVError("Enter the 8-digit code shown on the PS5")
    nonce = nonce or os.urandom(16)
    key1 = regist_key1(nonce)
    filler = b"A" * 480
    payload = filler[:199] + key1[8:] + filler[207:401] + key1[:8] + filler[409:]
    cipher = SessionCipher(regist_key0(int(pin)), nonce)
    payload += cipher.encrypt(f"Client-Type: {CLIENT_TYPE}\r\nNp-AccountId: {account_id}\r\n".encode())
    headers = (
        # The official app sends this malformed request line; the PS5 expects it.
        "POST /sie/ps5/rp/sess/rgst HTTP/1.1\r\n HTTP/1.1\r\n"
        "HOST: 10.0.2.15\r\n"
        f"User-Agent: {USER_AGENT}\r\n"
        "Connection: close\r\n"
        f"Content-Length: {len(payload)}\r\n"
        f"RP-Version: {RP_VERSION}\r\n\r\n"
    ).encode()
    return cipher, headers + payload


def parse_regist_reply(cipher: SessionCipher, reply: bytes) -> dict[str, str]:
    status = reply.split(b"\r\n", 1)[0]
    if b"200" not in status:
        raise TVError("The PS5 refused the code. Check it and that the PS5 is still on the Link Device screen.")
    body = cipher.decrypt(reply.split(b"\r\n")[-1]).decode("utf-8", errors="replace")
    info: dict[str, str] = {}
    for line in body.split("\r\n"):
        if ": " in line:
            k, v = line.split(": ", 1)
            info[k] = v
    if "PS5-RegistKey" not in info or "RP-Key" not in info:
        raise TVError("The PS5's reply couldn't be read (wrong code?)")
    return info


async def register(host: str, account_id: str, pin: str, timeout: float = 5.0) -> dict[str, str]:
    """Pair with a PS5 on its Link Device screen. Returns {'regist_key', 'rp_key', ...}."""
    def ping_link_mode() -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.0)
            for _ in range(3):
                s.sendto(b"SRC3", (host, RP_PORT))
                try:
                    return s.recv(64)[:4] == b"RES3"
                except OSError:
                    continue
        return False

    if not await asyncio.to_thread(ping_link_mode):
        raise TVError("The PS5 isn't ready to link. On the PS5 open Settings > System > Remote Play > "
                      "Link Device, then enter the code shown there.")
    cipher, request = regist_request(account_id, pin)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, RP_PORT), timeout)
    try:
        writer.write(request)
        await writer.drain()
        reply = await asyncio.wait_for(reader.read(4096), timeout)
    finally:
        writer.close()
    info = parse_regist_reply(cipher, reply)
    return {"regist_key": info["PS5-RegistKey"], "rp_key": info["RP-Key"],
            "nickname": info.get("PS5-Nickname", ""), "account_id": account_id}


# ----------------------------------------------------------------- wake-up
def wake_credential(regist_key: str) -> str:
    return str(int(bytes.fromhex(regist_key).decode(), 16))


def wake_message(regist_key: str) -> bytes:
    return (
        "WAKEUP * HTTP/1.1\n"
        f"user-credential:{wake_credential(regist_key)}\n"
        "client-type:vr\nauth-type:R\nmodel:w\napp-type:r\n"
        f"device-discovery-protocol-version:{ddp.VERSIONS[ddp.PS5_PORT]}\n"
    ).encode()


async def wake(host: str, regist_key: str) -> None:
    def send() -> None:
        with ddp._sock_lock, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.bind(("0.0.0.0", ddp.CLIENT_PORT))
            except OSError:
                s.bind(("0.0.0.0", 0))
            for _ in range(3):
                s.sendto(wake_message(regist_key), (host, ddp.PS5_PORT))
    await asyncio.to_thread(send)


# ----------------------------------------------------------------- rest mode
DID_PREFIX = bytes([0x00, 0x18, 0x00, 0x00, 0x00, 0x07, 0x00, 0x40, 0x00, 0x80])
MSG_SESSION_ID = 0x33
MSG_HEARTBEAT_REQUEST = 0xFE
MSG_HEARTBEAT_RESPONSE = 0x1FE
MSG_STANDBY = 0x50
MSG_LOGIN_PIN_REQUEST = 0x04
HEARTBEAT_PAYLOAD = bytes([0, 0, 0, 0, 1, 0xFE, 0, 0])


def session_keys(nonce: bytes, rp_key: bytes) -> tuple[bytes, bytes]:
    """(aes_key, rp_nonce) for the control session, from the console's nonce and the pairing RP-Key."""
    o0, o7 = (nonce[0] >> 3) * 16, (nonce[7] >> 3) * 16
    rp_nonce = bytes(((nonce[i] - 45 - i) ^ SES0[o0 + i]) % 256 for i in range(16))
    aes_key = bytes((((rp_key[i] + 24 + i) ^ nonce[i]) ^ SES1[o7 + i]) % 256 for i in range(16))
    return aes_key, rp_nonce


def ctrl_message(cipher: SessionCipher, msg_type: int, payload: bytes = b"") -> bytes:
    body = cipher.encrypt(payload) if payload else b""
    if not payload:
        cipher.enc_counter += 1  # empty messages still use up a counter, like the official client
    return struct.pack("!IHxx", len(payload), msg_type) + body


async def _http(host: str, path: str, headers: dict[str, str], keep: bool, timeout: float):
    """Send a GET and read the response head. Returns (status, headers, reader, writer)."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, RP_PORT), timeout)
    lines = [f"GET {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in headers.items()]
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    first, *rest = head.decode("latin-1").split("\r\n")
    status = int(first.split(" ")[1]) if len(first.split(" ")) > 1 else 0
    hdrs = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in rest if ":" in l)}
    if not keep:
        writer.close()
    return status, hdrs, reader, writer


REASONS = {
    0x80108B09: "The PS5 is already in a Remote Play session with another device",
    0x80108B10: "Remote Play is disabled on the PS5",
    0x80108B15: "The PS5 is in rest mode or busy",
    0x80108B02: "The pairing is no longer valid; link the PS5 again",
}


async def standby(host: str, regist_key: str, rp_key_hex: str, timeout: float = 6.0) -> None:
    """Put a PS5 that's on into rest mode."""
    base = {"Host": f"{host}:{RP_PORT}", "User-Agent": USER_AGENT}
    status, hdrs, _, _ = await _http(host, "/sie/ps5/rp/sess/init", {
        **base, "Connection": "close", "Content-Length": "0",
        "RP-Registkey": regist_key, "Rp-Version": RP_VERSION,
    }, keep=False, timeout=timeout)
    if status != 200 or "rp-nonce" not in hdrs:
        reason = hdrs.get("rp-application-reason", "")
        code = int(reason, 16) if reason else 0
        raise TVError(REASONS.get(code, f"The PS5 refused the session (HTTP {status}"
                                        f"{', reason ' + reason if reason else ''})"))
    nonce = base64.b64decode(hdrs["rp-nonce"])
    aes_key, rp_nonce = session_keys(nonce, bytes.fromhex(rp_key_hex))
    cipher = SessionCipher(aes_key, rp_nonce)
    b64 = lambda data: base64.b64encode(cipher.encrypt(data)).decode()  # noqa: E731 - counters 0..4 in order
    ctrl_headers = {
        **base, "Connection": "keep-alive", "Content-Length": "0",
        "RP-Auth": b64(bytes.fromhex(regist_key) + bytes(8)),
        "RP-Version": RP_VERSION,
        "RP-Did": b64(DID_PREFIX + os.urandom(16) + bytes(6)),
        "RP-ControllerType": "3",
        "RP-ClientType": "11",
        "RP-OSType": b64(OS_TYPE.encode().ljust(10, b"\x00")),
        "RP-ConPath": "1",
        "RP-StartBitrate": b64(bytes(4)),
        "RP-StreamingType": b64((1).to_bytes(4, "little")),
    }
    status, hdrs, reader, writer = await _http(host, "/sie/ps5/rp/sess/ctrl", ctrl_headers, keep=True,
                                               timeout=timeout)
    try:
        if status != 200 or "rp-server-type" not in hdrs:
            raise TVError(f"The PS5 refused the control session (HTTP {status})")
        cipher.decrypt(base64.b64decode(hdrs["rp-server-type"]))
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                raise TVError("The PS5 didn't start the session in time")
            head = await asyncio.wait_for(reader.readexactly(8), left)
            length, msg_type = struct.unpack("!IH", head[:6])
            payload = await asyncio.wait_for(reader.readexactly(length), left) if length else b""
            if payload:
                cipher.decrypt(payload)
            if msg_type == MSG_HEARTBEAT_REQUEST:
                writer.write(ctrl_message(cipher, MSG_HEARTBEAT_RESPONSE, HEARTBEAT_PAYLOAD))
            elif msg_type == MSG_LOGIN_PIN_REQUEST:
                raise TVError("The PS5 user has a login passcode; turn it off for Remote Play to work")
            elif msg_type == MSG_SESSION_ID:
                break
        writer.write(ctrl_message(cipher, MSG_STANDBY))
        await writer.drain()
        # The PS5 closes the connection as it goes to rest mode.
        try:
            await asyncio.wait_for(reader.read(), 5)
        except (asyncio.TimeoutError, OSError):
            pass
    except asyncio.IncompleteReadError as err:
        raise TVError("The PS5 closed the session unexpectedly") from err
    finally:
        writer.close()

