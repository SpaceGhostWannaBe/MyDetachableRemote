"""Offline tests: every driver against a simulated TV (no hardware needed).

Run:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TVCOMMANDER_HOME"] = tempfile.mkdtemp(prefix="tvc-test-")

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

from tvcommander.config import Store  # noqa: E402
from tvcommander.drivers import DRIVERS, Context, TVError  # noqa: E402
from tvcommander.manager import TV  # noqa: E402


def make(protocols: dict, host: str = "127.0.0.1", creds: dict | None = None):
    store = Store()
    rec = {"id": "tv-test", "host": host, "name": "Test", "protocols": protocols, "credentials": creds or {}}
    store.devices[rec["id"]] = rec
    changed: list[str] = []
    session = aiohttp.ClientSession()
    ctx = Context(store, session, changed.append, store.dir)
    return rec, ctx, session


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        async def call(*args, **kwargs):
            self.calls.append((name, *args))
            return {}
        return call


# --------------------------------------------------------------------------- webOS
class FakeWebOs(Recorder):
    instances: list["FakeWebOs"] = []

    def __init__(self, host, client_key=None, connect_timeout=2, **_):
        super().__init__()
        self.host, self.client_key = host, client_key
        self.connected = False
        self.tv_state = types.SimpleNamespace(
            is_on=True, volume=12, volume_status={"volumeMax": 100}, muted=False,
            current_app_id="com.webos.app.hdmi2", media_state=[], current_channel=None,
            apps={"netflix": {"id": "netflix", "title": "Netflix", "icon": "http://127.0.0.1/i.png"}},
            inputs={"com.webos.app.hdmi2": {"id": "HDMI_2", "label": "PlayStation", "appId": "com.webos.app.hdmi2",
                                            "connected": True}},
        )
        self.tv_info = types.SimpleNamespace(system={"modelName": "OLED55C3"}, connection={})
        FakeWebOs.instances.append(self)

    async def register_state_update_callback(self, cb):
        self.cb = cb

    async def connect(self):
        if self.client_key is None:
            self.client_key = "NEWKEY"
        self.connected = True
        return True

    def is_connected(self):
        return self.connected

    async def disconnect(self):
        self.connected = False


class DriverTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await self.session.close()

    async def test_webos(self):
        rec, ctx, self.session = make({"webos": {}})
        with mock.patch("aiowebostv.WebOsClient", FakeWebOs):
            d = DRIVERS["webos"](rec, ctx)
            self.assertFalse(d.is_paired())
            with self.assertRaises(TVError):
                await d.send_key("UP")
            await d.pair_start()
            self.assertEqual(rec["credentials"]["webos"]["client_key"], "NEWKEY")
            self.assertEqual(d.state["app"], "PlayStation")
            self.assertEqual(d.state["input"], "HDMI_2")
            await d.send_key("UP")
            await d.send_key("DIGIT_7")
            await d.volume_step(True)
            await d.set_volume(30)
            await d.set_mute(None)
            await d.media("PLAY_PAUSE")
            await d.power(False)
            apps = await d.get_apps()
            self.assertEqual(apps[0]["name"], "Netflix")
            await d.launch_app("netflix")
            inputs = await d.get_inputs()
            self.assertEqual(inputs[0]["name"], "PlayStation")
            await d.set_input("HDMI_2")
            await d.send_text("hello")
            await d.notify("hi")
            names = [c[0] for c in FakeWebOs.instances[-1].calls]
            for expected in ("button", "volume_up", "set_volume", "set_mute", "play", "power_off",
                             "launch_app", "set_input", "request", "send_message"):
                self.assertIn(expected, names)
            self.assertIn(("button", "7"), FakeWebOs.instances[-1].calls)
            self.assertIn(("set_mute", True), FakeWebOs.instances[-1].calls)

    # ----------------------------------------------------------------------- Samsung
    async def test_samsung(self):
        sent: list = []

        class FakeRemote:
            def __init__(self, host, port, token, name, timeout, key_press_delay):
                self.token = token or "TOKEN123"
                self.alive = False

            async def start_listening(self, cb):
                self.alive = True

            def is_alive(self):
                return self.alive

            async def send_command(self, cmd):
                sent.append(json.loads(cmd.get_payload()))

            async def app_list(self):
                return [{"appId": "111299001912", "name": "YouTube", "app_type": 2}]

            async def close(self):
                self.alive = False

        rec, ctx, self.session = make({"samsung": {"port": 8002}})
        with mock.patch("samsungtvws.async_remote.SamsungTVWSAsyncRemote", FakeRemote):
            d = DRIVERS["samsung"](rec, ctx)
            await d.pair_start()
            self.assertEqual(rec["credentials"]["samsung"]["token"], "TOKEN123")
            await d.send_key("VOL_UP")
            await d.send_key("BLUE")
            apps = await d.get_apps()
            await d.launch_app(apps[0]["id"])
            await d.send_text("abc")
        self.assertEqual(sent[0]["params"]["DataOfCmd"], "KEY_VOLUP")
        self.assertEqual(sent[1]["params"]["DataOfCmd"], "KEY_CYAN")
        self.assertEqual(sent[2]["params"]["data"]["action_type"], "DEEP_LINK")
        self.assertEqual(sent[3]["params"]["TypeOfRemote"], "SendInputString")

    # ----------------------------------------------------------------------- Android TV
    async def test_androidtv(self):
        keys: list = []

        class FakeATV:
            def __init__(self, client_name, certfile, keyfile, host, api_port, pair_port):
                self.is_on, self.current_app = True, "com.netflix.ninja"
                self.volume_info = {"level": 8, "max": 100, "muted": False}
                self.device_info = {"model": "BRAVIA 4K", "manufacturer": "Sony"}

            async def async_generate_cert_if_missing(self):
                return True

            async def async_start_pairing(self):
                pass

            async def async_finish_pairing(self, code):
                if code != "ABC123":
                    from androidtvremote2 import InvalidAuth
                    raise InvalidAuth("bad")

            async def async_connect(self):
                pass

            def keep_reconnecting(self, *_):
                pass

            def disconnect(self):
                pass

            def add_is_on_updated_callback(self, cb): pass
            def add_current_app_updated_callback(self, cb): pass
            def add_volume_info_updated_callback(self, cb): pass
            def add_is_available_updated_callback(self, cb): pass

            def send_key_command(self, code, direction="SHORT"):
                keys.append(code)

            def send_launch_app_command(self, link):
                keys.append("launch:" + link)

            def send_text(self, text):
                keys.append("text:" + text)

        rec, ctx, self.session = make({"androidtv": {"port": 6466}})
        with mock.patch("androidtvremote2.AndroidTVRemote", FakeATV):
            d = DRIVERS["androidtv"](rec, ctx)
            res = await d.pair_start()
            self.assertTrue(res["needs_code"])
            with self.assertRaises(TVError):
                await d.pair_finish("WRONG1")
            await d.pair_start()
            await d.pair_finish("abc123")
            self.assertTrue(d.is_paired())
            self.assertEqual(d.state["app"], "Netflix")
            self.assertEqual(d.state["volume"], 8)
            await d.send_key("OK")
            await d.media("PLAY_PAUSE")
            await d.power(False)
            await d.launch_app("com.google.android.youtube.tv")
            await d.send_text("hi")
        self.assertEqual(keys, ["DPAD_CENTER", "MEDIA_PLAY_PAUSE", "POWER",
                                "launch:com.google.android.youtube.tv", "text:hi"])

    # ----------------------------------------------------------------------- ADB
    async def test_adb(self):
        cmds: list[str] = []

        class FakeAdb:
            def __init__(self, host, port, default_transport_timeout_s):
                self.available = False

            async def connect(self, rsa_keys, auth_timeout_s, transport_timeout_s):
                self.available = True

            async def shell(self, cmd, read_timeout_s=None, timeout_s=None):
                cmds.append(cmd)
                if "query-activities" in cmd:
                    return "packageName=com.netflix.ninja\npackageName=com.amazon.tv.launcher\n"
                if "dumpsys" in cmd:
                    return "  mWakefulness=Awake\n  mCurrentFocus=Window{1 u0 com.netflix.ninja/.MainActivity}"
                return ""

            async def close(self):
                self.available = False

        rec, ctx, self.session = make({"adb": {"port": 5555}})
        with mock.patch("adb_shell.adb_device_async.AdbDeviceTcpAsync", FakeAdb):
            d = DRIVERS["adb"](rec, ctx)
            await d.pair_start()
            self.assertTrue(d.is_paired())
            await d.poll()
            self.assertEqual(d.state["power"], "on")
            self.assertEqual(d.state["app"], "Netflix")
            await d.send_key("HOME")
            apps = await d.get_apps()
            self.assertEqual([a["name"] for a in apps], ["Netflix"])
            await d.launch_app("com.netflix.ninja")
            await d.send_text("it's on")
            with self.assertRaises(TVError):
                await d.launch_app("bad; rm -rf /")
        self.assertIn("input keyevent KEYCODE_HOME", cmds)
        self.assertIn("input text 'it'\\''s%son'", cmds)

    # ----------------------------------------------------------------------- Cast
    async def test_cast(self):
        calls: list = []

        class MC:
            status = types.SimpleNamespace(player_state="PLAYING", title="Episode 1", artist=None,
                                           series_title="Show", album_name=None, images=[],
                                           adjusted_current_time=100.0, duration=1200.0)

            def register_status_listener(self, l): pass
            def update_status(self): pass
            def play(self): calls.append("play")
            def pause(self): calls.append("pause")
            def seek(self, t): calls.append(("seek", t))

        class FakeCast:
            status = types.SimpleNamespace(volume_level=0.21, volume_muted=False, display_name="Netflix")
            media_controller = MC()

            def wait(self, timeout=None): pass
            def disconnect(self, timeout=None): pass
            def register_status_listener(self, l): pass
            def set_volume(self, v): calls.append(("vol", v))
            def set_volume_muted(self, m): calls.append(("mute", m))

        rec, ctx, self.session = make({"cast": {"port": 8009, "uuid": "f458cb76bf75462692790c8241bb7c2e"}})
        with mock.patch("pychromecast.get_chromecast_from_host", lambda *a, **k: FakeCast()):
            d = DRIVERS["cast"](rec, ctx)
            await d.poll()
            self.assertEqual(d.state["volume"], 21)
            self.assertEqual(d.state["media"]["title"], "Episode 1")
            await d.set_volume(40)
            await d.set_mute(None)
            await d.media("PLAY_PAUSE")
            await d.media("REWIND")
        self.assertEqual(calls, [("vol", 0.4), ("mute", True), "pause", ("seek", 90.0)])

    async def test_cast_volume_patch(self):
        from pychromecast.controllers import receiver
        from tvcommander.drivers.cast import _patch_pychromecast

        import logging

        self.session = aiohttp.ClientSession()
        _patch_pychromecast()
        ctrl = receiver.ReceiverController.__new__(receiver.ReceiverController)
        ctrl.status = None
        ctrl.cast_type = "cast"
        ctrl._status_listeners = []
        ctrl.logger = logging.getLogger("test")
        ctrl._process_get_status({"status": {"volume": {"level": 0.21, "muted": False}}})
        ctrl._process_get_status({"status": {"applications": []}})
        self.assertAlmostEqual(ctrl.status.volume_level, 0.21)


# --------------------------------------------------------------------------- HTTP-based drivers
class HttpDriverTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hits: list = []
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        await self.session.close()
        await self.runner.cleanup()

    async def handle(self, request: web.Request) -> web.Response:
        body = await request.text()
        self.hits.append((request.method, request.path, body, dict(request.headers)))
        return await self.respond(request, body)

    # Sony -------------------------------------------------------------------
    async def test_sony(self):
        async def respond(request, body):
            if request.path == "/sony/IRCC":
                return web.Response(text="<ok/>")
            data = json.loads(body)
            m = data["method"]
            if request.headers.get("X-Auth-PSK") not in ("1234", None) and m == "getSystemInformation":
                return web.json_response({"error": [403, "Forbidden"], "id": 1})
            results = {
                "getPowerStatus": [{"status": "active"}],
                "getSystemInformation": [{"model": "XR-55A80J"}],
                "getRemoteControllerInfo": [{"bundled": True}, [{"name": "Confirm", "value": "AAAAAQAAAAEAAABlAw=="},
                                                                 {"name": "VolumeUp", "value": "AAAAAQAAAAEAAAASAw=="}]],
                "getVolumeInformation": [[{"target": "speaker", "volume": 14, "mute": False, "maxVolume": 100}]],
                "getPlayingContentInfo": [{"uri": "extInput:hdmi?port=2", "title": "HDMI 2"}],
                "getApplicationList": [[{"title": "YouTube", "uri": "com.sony.dtv.youtube", "icon": ""}]],
                "getCurrentExternalInputsStatus": [[{"uri": "extInput:hdmi?port=1", "title": "HDMI 1", "label": "Xbox"}]],
            }
            return web.json_response({"result": results.get(m, [None]), "id": 1})

        self.respond = respond
        rec, ctx, self.session = make({"sony": {}}, host=f"127.0.0.1:{self.port}")
        d = DRIVERS["sony"](rec, ctx)
        with self.assertRaises(TVError):
            await d.pair_finish("9999")
        await d.pair_finish("1234")
        await d.poll()
        self.assertEqual(d.state["volume"], 14)
        self.assertEqual(d.state["app"], "HDMI 2")
        await d.send_key("OK")
        await d.volume_step(True)
        await d.set_mute(True)
        await d.power(False)
        self.assertEqual((await d.get_inputs())[0]["name"], "Xbox")
        self.assertEqual((await d.get_apps())[0]["name"], "YouTube")
        ircc = [h for h in self.hits if h[1] == "/sony/IRCC"][0]
        self.assertIn("AAAAAQAAAAEAAABlAw==", ircc[2])
        self.assertEqual(ircc[3]["X-Auth-PSK"], "1234")
        methods = [json.loads(h[2])["method"] for h in self.hits if h[1] != "/sony/IRCC"]
        self.assertIn("setAudioVolume", methods)
        self.assertIn("setAudioMute", methods)
        self.assertIn("setPowerStatus", methods)

    # Vizio ------------------------------------------------------------------
    async def test_vizio(self):
        async def respond(request, body):
            ok = {"STATUS": {"RESULT": "SUCCESS"}}
            if request.path == "/pairing/start":
                return web.json_response({**ok, "ITEM": {"PAIRING_REQ_TOKEN": 777, "CHALLENGE_TYPE": 1}})
            if request.path == "/pairing/pair":
                data = json.loads(body)
                if data["RESPONSE_VALUE"] != "4321":
                    return web.json_response({"STATUS": {"RESULT": "INVALID_PIN"}})
                return web.json_response({**ok, "ITEM": {"AUTH_TOKEN": "Zabc"}})
            if request.headers.get("AUTH") != "Zabc":
                return web.json_response({"STATUS": {"RESULT": "INVALID_AUTH_TOKEN"}})
            values = {"/state/device/power_mode": 1, "/menu_native/dynamic/tv_settings/audio/volume": 25,
                      "/menu_native/dynamic/tv_settings/audio/mute": "Off",
                      "/menu_native/dynamic/tv_settings/devices/current_input": "HDMI-1"}
            if request.path.endswith("name_input"):
                return web.json_response({**ok, "ITEMS": [{"NAME": "HDMI-1", "VALUE": "Roku"}]})
            return web.json_response({**ok, "ITEMS": [{"VALUE": values.get(request.path), "HASHVAL": 99}]})

        self.respond = respond
        rec, ctx, self.session = make({"vizio": {"port": self.port}})
        d = DRIVERS["vizio"](rec, ctx)
        with mock.patch.object(type(d), "base_url", property(lambda s: f"http://127.0.0.1:{self.port}")):
            await d.pair_start()
            with self.assertRaises(TVError):
                await d.pair_finish("0000")
            await d.pair_start()
            await d.pair_finish("4321")
            await d.poll()
            self.assertEqual(d.state["volume"], 25)
            self.assertFalse(d.state["muted"])
            await d.send_key("VOL_UP")
            self.assertEqual((await d.get_inputs())[0]["name"], "Roku")
            await d.set_input("HDMI-1")
        key = [json.loads(h[2]) for h in self.hits if h[1] == "/key_command/"][0]
        self.assertEqual(key["KEYLIST"][0], {"CODESET": 5, "CODE": 1, "ACTION": "KEYPRESS"})
        modify = [json.loads(h[2]) for h in self.hits if h[0] == "PUT" and h[1].endswith("current_input")][0]
        self.assertEqual(modify, {"REQUEST": "MODIFY", "VALUE": "HDMI-1", "HASHVAL": 99})

    async def test_vizio_viziOS_features(self):
        """Apps, exact volume, quick settings, Blocked retry and the home-screen input (ViziOS 1.8)."""
        root = "/menu_native/dynamic/tv_settings"
        state = {"blocked": 1, "volume": 19, "sleep": "Off"}

        async def respond(request, body):
            ok = {"STATUS": {"RESULT": "SUCCESS"}}
            p = request.path
            data = json.loads(body) if body else {}
            if p == "/key_command/":
                if state["blocked"]:
                    state["blocked"] -= 1
                    return web.json_response({"STATUS": {"RESULT": "BLOCKED"}})
                return web.json_response(ok)
            if p == "/app/current":
                return web.json_response({**ok, "ITEM": {"VALUE": {"APP_ID": "1", "NAME_SPACE": 4,
                                                                   "MESSAGE": '{"app":"home"}'}}})
            if p == "/app/launch":
                return web.json_response(ok)
            if p == f"{root}/audio/volume":
                if request.method == "PUT":
                    state["volume"] = data["VALUE"]
                return web.json_response({**ok, "ITEMS": [{"VALUE": state["volume"], "HASHVAL": 5}]})
            if p == f"{root}/system":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "sleep_timer", "TYPE": "T_LIST_V1", "NAME": "Sleep Timer", "VALUE": state["sleep"],
                     "HASHVAL": 7}]})
            if p == "/menu_native/static/tv_settings/system":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "sleep_timer", "TYPE": "T_LIST_V1", "ELEMENTS": ["Off", "30 minutes"]}]})
            if p == f"{root}/system/sleep_timer":
                if request.method == "PUT":
                    state["sleep"] = data["VALUE"]
                return web.json_response({**ok, "ITEMS": [{"TYPE": "T_LIST_V1", "VALUE": state["sleep"], "HASHVAL": 7}]})
            if p == f"{root}/system/power":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "blank_screen", "TYPE": "T_ACTION_V1", "NAME": "Blank Screen", "HASHVAL": 8},
                    {"CNAME": "auto_power_off", "TYPE": "T_LIST_V1", "NAME": "Auto Power Off", "VALUE": "10 minutes"}]})
            if p == f"{root}/system/tv_information/network":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "wifi_signal_strength", "TYPE": "T_VALUE_V1", "NAME": "Wi-Fi Signal Strength", "VALUE": 62},
                    {"CNAME": "ipv6_address", "TYPE": "T_IP_ADDRESS_V1", "NAME": "IPv6 Address", "VALUE": "N/A"},
                    {"CNAME": "wifi_module", "TYPE": "T_STRING_V1", "NAME": "WiFi Module", "VALUE": "7638"}]})
            if p == f"{root}/system/tv_information/tv":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "serial_number", "TYPE": "T_STRING_V1", "NAME": "Serial Number", "VALUE": "SECRET"},
                    {"CNAME": "model_name", "TYPE": "T_STRING_V1", "NAME": "Model Name", "VALUE": "WHD32M-1030"}]})
            if p == f"{root}/system/power/blank_screen":
                return web.json_response({**ok, "ITEMS": [{"TYPE": "T_ACTION_V1", "HASHVAL": 8}]})
            if p == f"{root}/picture":
                return web.json_response({**ok, "ITEMS": [
                    {"CNAME": "backlight", "TYPE": "T_VALUE_V1", "NAME": "Brightness", "VALUE": 100, "HASHVAL": 9}]})
            if p == "/menu_native/static/tv_settings/picture":
                return web.json_response({**ok, "ITEMS": [{"CNAME": "backlight", "MINIMUM": 0, "MAXIMUM": 100}]})
            values = {"/state/device/power_mode": 1, f"{root}/audio/mute": "Off", f"{root}/devices/current_input": ""}
            if p in values:
                return web.json_response({**ok, "ITEMS": [{"VALUE": values[p], "HASHVAL": 1}]})
            return web.json_response({"STATUS": {"RESULT": "URI_NOT_FOUND"}})

        self.respond = respond
        rec, ctx, self.session = make({"vizio": {"port": self.port}}, creds={"vizio": {"token": "Zabc"}})
        d = DRIVERS["vizio"](rec, ctx)
        d.BLOCKED_RETRY_DELAY = 0
        d.LAUNCH_CHECK_DELAY = 0
        with mock.patch.object(type(d), "base_url", property(lambda s: f"http://127.0.0.1:{self.port}")):
            await d.poll()
            self.assertEqual(d.state["app"], "VIZIO Home")
            self.assertIsNone(d.state["input"])
            await d.send_key("HOME")  # first answer is BLOCKED, the retry goes through
            self.assertEqual(len([h for h in self.hits if h[1] == "/key_command/"]), 2)
            self.assertNotIn("EXIT", d.supported_keys())
            await d.set_volume(42)
            self.assertEqual(state["volume"], 42)
            status = {g["title"]: dict(g["items"]) for g in await d.get_status()}
            self.assertEqual(status["Network"], {"Wi-Fi signal": "62 of 100"})   # empty and left-out rows dropped
            self.assertEqual(status["This TV"], {"Model Name": "WHD32M-1030"})   # never the serial number
            self.assertEqual(status["Power and timers"]["Auto Power Off"], "10 minutes")
            d.state["muted"] = True  # stale: the TV says Off, so the old toggle would have muted it
            await d.set_mute(True)
            mute = [json.loads(h[2]) for h in self.hits if h[1].endswith("/audio/mute") and h[0] == "PUT"]
            self.assertEqual(mute[-1]["VALUE"], "On")
            await d.set_mute(None)  # toggle reads the TV (Off) and turns it on
            self.assertEqual(json.loads([h for h in self.hits if h[1].endswith("/audio/mute") and h[0] == "PUT"][-1][2])["VALUE"], "On")
            self.assertTrue(d.state["muted"])
            apps = await d.get_apps()
            self.assertIn("netflix", [a["id"] for a in apps])
            await d.launch_app("netflix")
            launch = [json.loads(h[2]) for h in self.hits if h[1] == "/app/launch"][0]
            self.assertEqual(launch["VALUE"], {"NAME_SPACE": 3, "APP_ID": "1", "MESSAGE": None})
            # The fake TV stays on Home, as a TV that is still starting up would: the launch is resent.
            await d._launch_check
            self.assertEqual(len([h for h in self.hits if h[1] == "/app/launch"]), 1 + d.LAUNCH_RETRIES)
            settings = {s["id"]: s for s in await d.get_settings()}
            self.assertEqual(settings["sleep_timer"]["options"], ["Off", "30 minutes"])
            self.assertEqual(settings["backlight"]["kind"], "range")
            self.assertEqual(settings["blank_screen"]["kind"], "action")
            await d.set_setting("sleep_timer", "30 minutes")
            self.assertEqual(state["sleep"], "30 minutes")
            await d.set_setting("blank_screen", None)
            action = [json.loads(h[2]) for h in self.hits if h[1].endswith("blank_screen") and h[0] == "PUT"][0]
            self.assertEqual(action["REQUEST"], "ACTION")
            with self.assertRaises(TVError):
                await d.set_setting("factory_reset", None)
            state["blocked"] = 2
            with self.assertRaises(TVError) as err:
                await d.send_key("HOME")
            self.assertIn("Try again", str(err.exception))

    # DLNA -------------------------------------------------------------------
    async def test_dlna(self):
        volume = {"v": 10}

        async def respond(request, body):
            if "SetVolume" in body:
                volume["v"] = int(body.split("<DesiredVolume>")[1].split("<")[0])
            if "GetVolume" in body:
                return web.Response(text=f"<s:Envelope><s:Body><u:GetVolumeResponse><CurrentVolume>{volume['v']}"
                                         "</CurrentVolume></u:GetVolumeResponse></s:Body></s:Envelope>")
            if "GetMute" in body:
                return web.Response(text="<s:Envelope><s:Body><u:GetMuteResponse><CurrentMute>0</CurrentMute>"
                                         "</u:GetMuteResponse></s:Body></s:Envelope>")
            return web.Response(text="<ok/>")

        self.respond = respond
        rec, ctx, self.session = make({"dlna": {"rc_url": f"http://127.0.0.1:{self.port}/rc"}})
        d = DRIVERS["dlna"](rec, ctx)
        await d.poll()
        self.assertEqual(d.state["volume"], 10)
        await d.volume_step(True)
        self.assertEqual(volume["v"], 11)
        await d.set_mute(None)
        self.assertIn("<DesiredMute>1</DesiredMute>", self.hits[-1][2])

    async def test_dlna_blocked(self):
        async def respond(request, body):
            return web.Response(status=500, text="<errorCode>606</errorCode>")

        self.respond = respond
        rec, ctx, self.session = make({"dlna": {"rc_url": f"http://127.0.0.1:{self.port}/rc"}})
        d = DRIVERS["dlna"](rec, ctx)
        with self.assertRaises(TVError):
            await d.poll()
        self.assertFalse(d.supports("volume"))


# --------------------------------------------------------------------------- routing
class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_fallback_and_priority(self):
        rec, ctx, session = make({"webos": {}, "cast": {"port": 8009}})
        try:
            tv = TV(rec, ctx)
            # webOS unpaired -> volume goes to Cast; keys explain pairing is needed.
            used = []

            async def cast_vol(level):
                used.append(("cast", level))

            tv.drivers["cast"].set_volume = cast_vol
            await tv.do("volume_set", 33)
            self.assertEqual(used, [("cast", 33)])
            with self.assertRaisesRegex(TVError, "Pair LG webOS first"):
                await tv.do("key", "UP")
            # Once paired, webOS wins.
            rec["credentials"]["webos"] = {"client_key": "k"}

            async def webos_vol(level):
                used.append(("webos", level))

            tv.drivers["webos"].set_volume = webos_vol
            await tv.do("volume_set", 44)
            self.assertEqual(used[-1], ("webos", 44))
            pub = tv.public()
            self.assertIn("UP", pub["keys"])
            self.assertIn("PLAY_PAUSE", pub["media_keys"])
        finally:
            await session.close()

    async def test_vizio_with_cast_media_buttons(self):
        """Cast's extra media buttons (Stop, Next, ...) appear only while something plays through Cast."""
        from tvcommander.manager import is_generic_name
        rec, ctx, session = make({"vizio": {"port": 7345}, "cast": {"port": 8009}},
                                 creds={"vizio": {"token": "t"}})
        try:
            tv = TV(rec, ctx)
            keys = set(tv.public()["media_keys"])
            self.assertIn("PLAY_PAUSE", keys)
            self.assertNotIn("STOP", keys)
            self.assertNotIn("NEXT", keys)
            tv.drivers["cast"].state["media"] = {"state": "playing"}
            self.assertIn("STOP", tv.public()["media_keys"])
            self.assertTrue(is_generic_name("VIZIOTV"))
            self.assertFalse(is_generic_name("Guest Bedroom"))
        finally:
            await session.close()



class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def test_webos_screen_capture(self):
        """The TV returns a capture URL on itself; it is downloaded and served by /screen."""
        jpeg = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"fake" + bytes([0xFF, 0xD9])
        calls = []

        async def capture(_req):
            return web.Response(body=jpeg, content_type="image/jpeg")

        app = web.Application()
        app.router.add_get("/resources/abc/capture.jpg", capture)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        rec, ctx, session = make({"webos": {}}, creds={"webos": {"client_key": "k"}})
        try:
            d = DRIVERS["webos"](rec, ctx)

            async def fake_call(name, *args):
                calls.append((name, *args))
                return {"imageUri": f"http://127.0.0.1:{port}/resources/abc/capture.jpg"}

            d._call = fake_call
            self.assertIn("screen", d.caps)
            self.assertEqual(await d.screenshot(), (jpeg, "image/jpeg"))
            self.assertEqual(calls, [("request", "tv/executeOneShot", {})])  # no ssap:// prefix: the library adds it

            # A capture URL pointing anywhere but the TV itself is refused.
            async def elsewhere(name, *args):
                return {"imageUri": "http://203.0.113.9/capture.jpg"}

            d._call = elsewhere
            with self.assertRaises(TVError):
                await d.screenshot()
        finally:
            await session.close()
            await runner.cleanup()

class PlayStationTests(unittest.IsolatedAsyncioTestCase):
    STANDBY = (b"HTTP/1.1 620 Server Standby\nhost-type:PS5\nhost-name:PS5-569\nhost-id:ABCDEF012345\n"
               b"host-request-port:997\ndevice-discovery-protocol-version:00030010\nsystem-version:14230000\n")
    PLAYING = (b"HTTP/1.1 200 Ok\nhost-type:PS5\nhost-name:PS5-569\nhost-id:ABCDEF012345\n"
               b"running-app-name:Astro Bot\nrunning-app-titleid:PPSA01234\nsystem-version:14230000\n")

    def test_parse_reply(self):
        from tvcommander.drivers import ddp
        r = ddp.parse_reply(self.STANDBY)
        self.assertEqual((r["code"], r["power"], r["host-name"]), (620, "standby", "PS5-569"))
        self.assertEqual(ddp.parse_reply(self.PLAYING)["power"], "on")
        self.assertIsNone(ddp.parse_reply(b"garbage"))
        self.assertEqual(ddp.search_message(), b"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:00030010\n")

    async def test_driver_status_and_game(self):
        from tvcommander.drivers import ddp
        rec, ctx, session = make({"playstation": {}})
        try:
            d = DRIVERS["playstation"](rec, ctx)
            self.assertTrue(d.is_paired())  # status needs no pairing
            replies = [ddp.parse_reply(self.STANDBY), ddp.parse_reply(self.PLAYING), None]
            with mock.patch.object(ddp, "query", mock.AsyncMock(side_effect=replies)):
                await d.poll()
                self.assertEqual((d.state["power"], d.status), ("standby", "ready"))
                self.assertEqual(d.info["name"], "PS5-569")
                self.assertEqual(d.describe()["detail"], "System software 14.23")
                await d.poll()
                self.assertEqual((d.state["power"], d.state["app"]), ("on", "Astro Bot"))
                await d.poll()  # no answer: fully off
                self.assertEqual(d.status, "offline")
        finally:
            await session.close()

if __name__ == "__main__":
    unittest.main()
