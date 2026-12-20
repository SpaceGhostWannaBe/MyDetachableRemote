"""Local HTTP + WebSocket server that the GUI talks to."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp
from aiohttp import WSMsgType, web
from yarl import URL

from . import nettools
from .admin import Admin
from .config import config_dir
from .drivers import TVError, friendly_error
from .drivers import base as caps
from .manager import Manager
from . import tts
from .plex import Plex, item as plex_item, player_for
from .netutil import local_ip_for, primary_ipv4

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
# "android" when the Android app runs the server on a phone (set by the app), else "desktop".
PLATFORM = os.environ.get("TVCOMMANDER_PLATFORM", "desktop")
# What a TV fetches from the server: spoken clips and Plex streams. With media_only, other
# devices on the network may fetch only these; everything else answers to this device alone.
MEDIA_PATHS = ("/api/tts/", "/plex/stream/", "/api/plex/photo")
_last_request = time.monotonic()


def idle_seconds() -> float:
    """Seconds since the last request: the Android app stops the server after a long quiet spell."""
    return time.monotonic() - _last_request


def _host_allowed(host_header: str) -> bool:
    """Only IP literals and localhost - blocks DNS-rebinding attacks from web pages."""
    if host_header.startswith("["):
        host = host_header[1:].split("]")[0]  # [::1]:8765
    else:
        host = host_header.split(":")[0]
    if host in ("localhost", ""):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


@web.middleware
async def guard(request: web.Request, handler):
    global _last_request
    _last_request = time.monotonic()
    if not _host_allowed(request.host or ""):
        return web.json_response({"error": "Forbidden host"}, status=403)
    if request.app.get("media_only") and request.remote not in ("127.0.0.1", "::1") \
            and not (request.method in ("GET", "HEAD") and request.path.startswith(MEDIA_PATHS)):
        return web.json_response({"error": "Only this device can use the remote"}, status=403)
    if request.path.startswith("/api/") and request.method not in ("GET", "HEAD"):
        # A custom header can't be sent cross-origin without CORS, which we never grant.
        if request.headers.get("X-TVC") != "1":
            return web.json_response({"error": "Missing X-TVC header"}, status=403)
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except TVError as err:
        log.info("%s %s -> %s", request.method, request.path, err)
        return web.json_response({"error": str(err)}, status=400)
    except Exception as err:  # noqa: BLE001
        log.exception("request failed: %s", request.path)
        return web.json_response({"error": friendly_error(err)}, status=500)


def create_app(manager: Manager, lan: bool = False, port: int = 8765, media_only: bool = False) -> web.Application:
    """media_only: the server listens on the network only so TVs can fetch clips and streams."""
    app = web.Application(middlewares=[guard])
    app["media_only"] = media_only and not lan
    routes = web.RouteTableDef()
    icon_cache: dict[tuple[str, str], tuple[bytes, str] | None] = {}
    admin = Admin(manager, f"http://{primary_ipv4()}:{port}" if lan else None)
    app["admin"] = admin
    tool_slots = asyncio.Semaphore(3)
    clips = tts.Clips()
    plex_holder: list[Plex] = []

    def plex() -> Plex:
        if not plex_holder:
            plex_holder.append(Plex(manager.session))
        return plex_holder[0]

    async def body(request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except (ValueError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    @routes.get("/")
    async def index(_: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @routes.get("/api/info")
    async def info(_: web.Request) -> web.Response:
        """What this server is: lets clients and a second copy of the app find the hub."""
        from . import APP_NAME, __version__
        return web.json_response({"app": APP_NAME, "version": __version__, "api": 1, "lan": lan,
                                  "platform": PLATFORM, "features": ["tvs", "admin", "plex"]})

    @routes.get("/api/state")
    async def state(_: web.Request) -> web.Response:
        snap = manager.snapshot()
        snap["lan_url"] = f"http://{primary_ipv4()}:{port}" if lan else None
        return web.json_response(snap)

    @routes.post("/api/scan")
    async def scan(_: web.Request) -> web.Response:
        if not manager.scanning:
            asyncio.create_task(manager.scan())
        return web.json_response({"started": True})

    @routes.post("/api/devices")
    async def add(request: web.Request) -> web.Response:
        data = await body(request)
        device_id = await manager.add_host(str(data.get("host", "")).strip())
        return web.json_response({"id": device_id})

    @routes.patch("/api/devices/{id}")
    async def update(request: web.Request) -> web.Response:
        await manager.update(request.match_info["id"], await body(request))
        return web.json_response({"ok": True})

    @routes.delete("/api/devices/{id}")
    async def remove(request: web.Request) -> web.Response:
        await manager.remove(request.match_info["id"])
        return web.json_response({"ok": True})

    @routes.post("/api/devices/{id}/do")
    async def do(request: web.Request) -> web.Response:
        data = await body(request)
        tv = manager.get(request.match_info["id"])
        note = await tv.do(str(data.get("action")), data.get("value"))
        return web.json_response({"ok": True, "note": note if isinstance(note, str) else None})

    @routes.get("/api/voices")
    async def voices(request: web.Request) -> web.Response:
        return web.json_response({"voices": [{"id": v, "name": n} for v, n in tts.VOICES]})

    @routes.post("/api/devices/{id}/speak")
    async def speak(request: web.Request) -> web.Response:
        data = await body(request)
        tv = manager.get(request.match_info["id"])
        info = tv.public()
        if caps.PLAY_AUDIO not in info["caps"]:
            raise TVError("This TV can't play spoken messages (it needs Google Cast)")
        if info["state"].get("power") not in (None, "on"):
            raise TVError("Turn the TV on first: spoken messages play through Google Cast")
        audio = await tts.synthesize(manager.session, str(data.get("text", "")), data.get("voice"))
        clip = clips.add(audio)
        ext = tts.clip_format()
        url = f"http://{local_ip_for(tv.rec['host'])}:{port}/api/tts/{clip}.{ext}"
        await tv.run(caps.PLAY_AUDIO, lambda d: d.play_audio(url, "Message", tts.CLIP_TYPES[ext]))
        return web.json_response({"ok": True})

    @routes.get("/api/tts/{clip}.{ext}")
    async def tts_clip(request: web.Request) -> web.Response:
        ext = request.match_info["ext"]
        audio = clips.get(request.match_info["clip"]) if ext == tts.clip_format() else None
        if audio is None:
            raise web.HTTPNotFound()
        return web.Response(body=audio, content_type=tts.CLIP_TYPES[ext],
                            headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})

    @routes.post("/api/devices/{id}/refresh")
    async def refresh(request: web.Request) -> web.Response:
        await manager.refresh(request.match_info["id"])
        return web.json_response({"ok": True})

    @routes.post("/api/devices/{id}/detect-mac")
    async def detect_mac(request: web.Request) -> web.Response:
        mac = await manager.detect_mac(request.match_info["id"])
        if not mac:
            raise TVError("Couldn't find the MAC address. Turn the TV on and try again, or type it in.")
        return web.json_response({"mac": mac})

    @routes.get("/api/devices/{id}/apps")
    async def apps(request: web.Request) -> web.Response:
        return web.json_response(await manager.get(request.match_info["id"]).apps())

    @routes.get("/api/devices/{id}/inputs")
    async def inputs(request: web.Request) -> web.Response:
        return web.json_response({"inputs": await manager.get(request.match_info["id"]).inputs()})

    @routes.get("/api/devices/{id}/status")
    async def status(request: web.Request) -> web.Response:
        return web.json_response({"status": await manager.get(request.match_info["id"]).status()})

    @routes.get("/api/devices/{id}/settings")
    async def settings(request: web.Request) -> web.Response:
        return web.json_response({"settings": await manager.get(request.match_info["id"]).settings()})

    @routes.get("/api/devices/{id}/icon")
    async def icon(request: web.Request) -> web.StreamResponse:
        tv = manager.get(request.match_info["id"])
        app_id = request.query.get("app", "")
        key = (tv.id, app_id)
        if key not in icon_cache:
            drivers = tv.candidates(caps.APPS)
            icon_cache[key] = await drivers[0].app_icon(app_id) if drivers else None
        hit = icon_cache[key]
        if not hit:
            raise web.HTTPNotFound()
        return web.Response(body=hit[0], content_type=hit[1].split(";")[0],
                            headers={"Cache-Control": "max-age=86400"})

    @routes.get("/api/devices/{id}/screen")
    async def screen(request: web.Request) -> web.Response:
        tv = manager.get(request.match_info["id"])
        image, content_type = await tv.run(caps.SCREEN, lambda d: d.screenshot())
        return web.Response(body=image, content_type=content_type, headers={"Cache-Control": "no-store"})

    @routes.post("/api/devices/{id}/pair")
    async def pair(request: web.Request) -> web.Response:
        data = await body(request)
        result = await manager.pair(request.match_info["id"], str(data.get("protocol")),
                                    str(data.get("step", "start")), data.get("code"))
        return web.json_response(result)

    @routes.post("/api/group")
    async def group(request: web.Request) -> web.Response:
        data = await body(request)
        ids = [str(i) for i in data.get("ids") or []]
        results = await manager.group(ids, str(data.get("action")), data.get("value"))
        return web.json_response({"results": results})

    # ------------------------------------------------------------ Plex
    @routes.get("/api/plex")
    async def plex_status(_: web.Request) -> web.Response:
        return web.json_response(plex().status())

    @routes.post("/api/plex/link")
    async def plex_link(_: web.Request) -> web.Response:
        return web.json_response(await plex().link_start())

    @routes.post("/api/plex/signout")
    async def plex_signout(_: web.Request) -> web.Response:
        plex().sign_out()
        return web.json_response(plex().status())

    @routes.get("/api/plex/home")
    async def plex_home(_: web.Request) -> web.Response:
        px = plex()
        home, libs = await asyncio.gather(px.home(), px.libraries())
        return web.json_response({**home, "libraries": libs, "server": px.data.get("name")})

    @routes.get("/api/plex/library/{key}")
    async def plex_library(request: web.Request) -> web.Response:
        try:
            start = int(request.query.get("start", "0"))
        except ValueError:
            start = 0
        q = request.query
        filters = {f: q[f] for f in ("genre", "contentRating", "decade", "resolution", "unwatched") if q.get(f)}
        return web.json_response(await plex().library(request.match_info["key"], start, q.get("sort", "titleSort"),
                                                      filters, q.get("type")))

    @routes.get("/api/plex/filters/{key}")
    async def plex_filters(request: web.Request) -> web.Response:
        return web.json_response(await plex().filters(request.match_info["key"]))

    @routes.get("/api/plex/children/{key}")
    async def plex_children(request: web.Request) -> web.Response:
        return web.json_response(await plex().children(request.match_info["key"]))

    @routes.get("/api/plex/search")
    async def plex_search(request: web.Request) -> web.Response:
        return web.json_response({"items": await plex().search(request.query.get("q", ""))})

    @routes.get("/api/plex/photo")
    async def plex_photo(request: web.Request) -> web.Response:
        def size(name: str, default: int) -> int:
            try:
                return max(40, min(1920, int(request.query.get(name, default))))
            except ValueError:
                return default
        try:
            image, content_type = await plex().photo(request.query.get("path", ""), size("w", 240), size("h", 360))
        except TVError:
            raise web.HTTPNotFound()
        return web.Response(body=image, content_type=content_type.split(";")[0],
                            headers={"Cache-Control": "max-age=86400", "Access-Control-Allow-Origin": "*"})

    async def plex_route(tv) -> tuple[str | None, dict[str, Any] | None]:
        """How a title reaches this TV: "app" (its own Plex app), "cast", or None."""
        info = tv.public()
        player = player_for({**tv.rec, "name": tv.label}, await plex().players()) if plex().signed_in else None
        if player is not None:
            return "app", player
        return ("cast" if caps.PLAY_VIDEO in info["caps"] else None), None

    @routes.get("/api/devices/{id}/plex")
    async def plex_how(request: web.Request) -> web.Response:
        tv = manager.get(request.match_info["id"])
        route, player = await plex_route(tv)
        return web.json_response({"route": route, "player": player.get("name") if player else None})

    @routes.post("/api/devices/{id}/plex")
    async def plex_play(request: web.Request) -> web.Response:
        data = await body(request)
        tv = manager.get(request.match_info["id"])
        px = plex()
        key = str(data.get("key", ""))
        meta = await px.metadata(key)
        if meta.get("type") not in ("movie", "episode"):
            raise TVError("Pick a movie or an episode to play")
        offset = int(meta.get("viewOffset") or 0) if data.get("resume") else 0
        entry = plex_item(meta)
        route, player = await plex_route(tv)
        if route == "app":
            try:
                await px.play_in_app(player, key, offset)
                log.info("Plex: %s on %s through its Plex app", entry["title"], tv.label)
                return web.json_response({"ok": True, "via": "app"})
            except TVError as err:
                if caps.PLAY_VIDEO not in tv.public()["caps"]:
                    raise
                log.info("Plex: the Plex app on %s didn't take it (%s); trying Google Cast", tv.label, err)
        elif route is None:
            raise TVError("This TV can't play Plex from here: it needs Google Cast or the Plex app")
        if tv.public()["state"].get("power") not in (None, "on"):
            raise TVError("Turn the TV on first: Plex plays through Google Cast")
        hub = f"http://{local_ip_for(tv.rec['host'])}:{port}"
        sid, path = px.new_stream(key, offset)
        url = f"{hub}/plex/stream/{sid}/{path}"
        image = f"{hub}/api/plex/photo?path={quote(entry['art'] or entry['poster'] or '')}&w=1280&h=720" \
            if entry["art"] or entry["poster"] else None
        subtitle = entry["subtitle"] if meta.get("type") == "episode" else None
        await tv.run(caps.PLAY_VIDEO, lambda d: d.play_video(url, "application/x-mpegURL", entry["title"],
                                                             subtitle, image))
        log.info("Plex: %s on %s through Google Cast", entry["title"], tv.label)
        return web.json_response({"ok": True, "via": "cast"})

    @routes.get("/plex/stream/{sid}/{tail:.*}")
    async def plex_stream(request: web.Request) -> web.StreamResponse:
        """The TV fetches its stream here; the hub adds the Plex token and passes the bytes on."""
        px = plex()
        target = px.stream_target(request.match_info["sid"], request.match_info["tail"],
                                  request.rel_url.raw_query_string)
        if target is None:
            raise web.HTTPNotFound()
        try:
            # encoded=True: the transcoder's profile is itself a query string, and must stay encoded.
            upstream = await manager.session.get(URL(target, encoded=True),
                                                 headers={**px.headers(), "Accept": "*/*", "Accept-Encoding": "identity"},
                                                 timeout=aiohttp.ClientTimeout(total=None, sock_read=60))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise web.HTTPBadGateway()
        try:
            resp = web.StreamResponse(status=upstream.status, headers={
                "Content-Type": upstream.headers.get("Content-Type", "application/octet-stream"),
                "Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})
            if upstream.content_length is not None and "Content-Encoding" not in upstream.headers:
                resp.content_length = upstream.content_length
            await resp.prepare(request)
            async for chunk in upstream.content.iter_chunked(64 * 1024):
                await resp.write(chunk)
            await resp.write_eof()
            return resp
        except (ConnectionResetError, aiohttp.ClientError, asyncio.CancelledError):
            raise
        finally:
            upstream.release()

    # ------------------------------------------------------------ admin panel
    @routes.get("/api/admin/overview")
    async def admin_overview(_: web.Request) -> web.Response:
        return web.json_response(await admin.overview())

    @routes.get("/api/admin/tvs")
    async def admin_tvs(_: web.Request) -> web.Response:
        return web.json_response({"tvs": admin.tv_health()})

    @routes.get("/api/admin/netscan")
    async def admin_scan_state(_: web.Request) -> web.Response:
        return web.json_response({"scanning": admin.scanning, "progress": admin.progress,
                                  "error": admin.last_error, "scan": admin.latest_scan(),
                                  "history": admin.history()})

    @routes.get("/api/admin/netscan/{id}")
    async def admin_scan_get(request: web.Request) -> web.Response:
        from .netscan import load_scan
        scan = load_scan(request.match_info["id"])
        if scan is None:
            raise web.HTTPNotFound()
        return web.json_response(scan)

    @routes.post("/api/admin/netscan")
    async def admin_scan_start(request: web.Request) -> web.Response:
        data = await body(request)
        admin.start_scan(str(data["network"]) if data.get("network") else None)
        return web.json_response({"started": True})

    @routes.post("/api/admin/tools/{name}")
    async def admin_tool(request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if name not in nettools.TOOLS:
            raise web.HTTPNotFound()
        data = await body(request)
        async with tool_slots:
            result = await nettools.run_tool(name, data)
        log.info("Admin tool %s %s", name, data.get("host") or data.get("mac") or "")
        return web.json_response(result)

    @routes.get("/api/admin/log")
    async def admin_log(request: web.Request) -> web.Response:
        try:
            lines = int(request.query.get("lines", "400"))
        except ValueError:
            lines = 400
        return web.json_response({"lines": await asyncio.to_thread(admin.log_tail, lines),
                                  "file": str(admin.log_path())})

    @routes.get("/api/admin/report.{fmt}")
    async def admin_report(request: web.Request) -> web.Response:
        fmt = request.match_info["fmt"]
        if fmt not in ("txt", "json"):
            raise web.HTTPNotFound()
        r = await admin.report()
        name = "tv-commander-report." + fmt
        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
        if fmt == "json":
            return web.Response(text=json.dumps(r, indent=1), content_type="application/json", headers=headers)
        return web.Response(text=admin.report_text(r), content_type="text/plain", charset="utf-8",
                            headers=headers)

    @routes.post("/api/admin/report")
    async def admin_report_save(_: web.Request) -> web.Response:
        return web.json_response(await admin.save_report())

    @routes.post("/api/admin/open-folder")
    async def admin_open_folder(request: web.Request) -> web.Response:
        # Opens a folder on this PC, so only the PC itself may ask (not phones in --lan mode).
        if request.remote not in ("127.0.0.1", "::1"):
            raise TVError("Folders can only be opened on the PC running TV Commander")
        if PLATFORM == "android":
            raise TVError("The phone app keeps its files inside the app: use Download instead")
        which = (await body(request)).get("which")
        folder = config_dir() / ("reports" if which == "reports" else ("scans" if which == "scans" else ""))
        folder.mkdir(exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606 - our own data folder
        else:
            await asyncio.create_subprocess_exec("open" if sys.platform == "darwin" else "xdg-open", str(folder))
        return web.json_response({"ok": True, "folder": str(folder)})

    @routes.get("/ws")
    async def websocket(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        queue = manager.subscribe()
        await ws.send_json({"type": "devices", **manager.snapshot()})

        async def pump() -> None:
            while True:
                event = await queue.get()
                await ws.send_json(event)

        sender = asyncio.create_task(pump())
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if data.get("type") == "focus":
                    manager.focus = data.get("id")
                    if manager.focus in manager.tvs:
                        asyncio.create_task(manager.refresh(manager.focus))
        finally:
            sender.cancel()
            manager.unsubscribe(queue)
        return ws

    app.add_routes(routes)
    app.router.add_static("/static/", WEB_DIR, append_version=False)
    return app


async def serve(manager: Manager, host: str, port: int, lan: bool, ready: asyncio.Event | None = None,
                stop: asyncio.Event | None = None, media_only: bool = False) -> None:
    await manager.start()
    app = create_app(manager, lan, port, media_only)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    if ready is not None:
        ready.set()
    try:
        await (stop.wait() if stop else asyncio.Event().wait())
    finally:
        await runner.cleanup()
        await manager.stop()
