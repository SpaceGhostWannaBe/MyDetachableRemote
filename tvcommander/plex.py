"""Plex on the TVs: sign in once, browse the library on the page, and play a title on a TV.

A title reaches a TV one of two ways:
* the TV's own Plex app, when it is signed in to the same account and takes commands through the
  Plex server (Plex for LG does). Plex then plays it with its own player, subtitles and all;
* Google Cast otherwise (the Vizios). The TV gets an HLS stream that the Plex server makes and the
  hub passes on, so the Plex token never leaves this computer.

The sign-in lives in plex.json in the config folder (mode 600). A sign-in saved by the old TV box
(box.json, same folder) is picked up the first time."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import secrets
import time
import uuid
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp

from . import APP_NAME, __version__
from .config import config_dir
from .drivers import TVError

log = logging.getLogger(__name__)

TYPES = ("movie", "show", "season", "episode")
STREAM_TTL = 12 * 3600      # how long a TV may keep fetching one stream
LINK_TTL = 600              # a plex.tv/link code is good for 10 minutes
PAGE = 60                   # titles fetched at a time
SORTS = [("titleSort", "Title"), ("addedAt:desc", "Recently added"), ("originallyAvailableAt:desc", "Newest"),
         ("originallyAvailableAt", "Oldest"), ("audienceRating:desc", "Highest rated"),
         ("lastViewedAt:desc", "Recently watched"), ("duration", "Shortest"), ("random", "Shuffle")]
FILTER_FIELDS = ("genre", "contentRating", "decade", "resolution")
FILTER_VALUE = re.compile(r"[A-Za-z0-9%._-]{1,40}")


def _private(address: str | None) -> bool:
    try:
        return ipaddress.ip_address(address or "").is_private
    except ValueError:
        return False


def item(m: dict[str, Any]) -> dict[str, Any]:
    """A Plex metadata record as the page shows it."""
    kind = m.get("type")
    title = m.get("title") or ""
    poster = m.get("thumb")
    if kind == "episode":
        heading, sub = m.get("grandparentTitle") or title, f"S{m.get('parentIndex', '?')} E{m.get('index', '?')} · {title}"
        poster = m.get("grandparentThumb") or m.get("parentThumb") or poster
    elif kind == "season":
        heading = m.get("parentTitle") or title
        sub = f"{title} · {m['leafCount']} episodes" if m.get("leafCount") else title
        poster = poster or m.get("parentThumb")
    elif kind == "show":
        heading = title
        seasons = m.get("childCount")
        sub = " · ".join(x for x in (f"{seasons} season{'s' if seasons != 1 else ''}" if seasons else "",
                                     str(m.get("year") or "")) if x)
    else:
        heading = title
        sub = " · ".join(x for x in (str(m.get("year") or ""), m.get("contentRating") or "") if x)
    return {
        "key": str(m.get("ratingKey") or ""),
        "type": kind,
        "title": heading,
        "subtitle": sub,
        "summary": (m.get("summary") or "").strip(),
        "poster": poster,
        "still": m.get("thumb") if kind == "episode" else None,
        "art": m.get("art") or m.get("grandparentArt"),
        "duration": m.get("duration"),
        "offset": m.get("viewOffset") or 0,
        # A show or season is watched when every episode is; a movie or episode once it was seen to the end.
        "watched": (bool(m.get("leafCount")) and m.get("viewedLeafCount", 0) >= m["leafCount"]) if kind in ("show", "season")
        else bool(m.get("viewCount")) and not m.get("viewOffset"),
        "unwatched": m.get("leafCount", 0) - m.get("viewedLeafCount", 0) if kind in ("show", "season") else None,
    }


def model_tokens(text: str) -> set[str]:
    """Model numbers in a name: "LG webOS TV UA7500ZUA" and "LG 55UA7500ZUA.BUSYLKR" share UA7500ZUA."""
    tokens = set()
    for word in re.split(r"[^A-Za-z0-9]+", text or ""):
        if len(word) >= 6 and re.search(r"\d", word) and re.search(r"[A-Za-z]", word):
            tokens.add(word.upper())
            tokens.add(re.sub(r"^\d+", "", word.upper()))   # 55UA7500ZUA -> UA7500ZUA (screen size first)
    return {t for t in tokens if len(t) >= 6}


def player_for(tv: dict[str, Any], players: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The Plex app running on this TV, matched by its address or by the model number in its name."""
    host = tv.get("host")
    for p in players:
        if p.get("address") == host:
            return p
    mine = model_tokens(" ".join(str(tv.get(k) or "") for k in ("name", "model")))
    if not mine:
        return None
    for p in players:
        if mine & model_tokens(p.get("name", "")):
            return p
    return None


class Plex:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self.path = config_dir() / "plex.json"
        self.data: dict[str, Any] = self._load()
        self.link: dict[str, Any] = {}
        self._link_task: asyncio.Task | None = None
        self.streams: dict[str, dict[str, Any]] = {}
        self._players: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self._command = int(time.time()) % 100000

    # ------------------------------------------------------------ settings
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        data: dict[str, Any] = {"client_id": f"tvcommander-plex-{uuid.uuid4().hex[:10]}"}
        try:  # the old TV box's sign-in
            box = json.loads((config_dir() / "box.json").read_text(encoding="utf-8"))
            old = box.get("plex") or {}
            if old.get("token") and old.get("base"):
                data.update(token=old["token"], base=old["base"], name=old.get("name") or "Plex")
                if box.get("client_id"):
                    data["client_id"] = box["client_id"]
                log.info("Plex: using the sign-in saved by the old TV box (server %s)", data["name"])
        except (OSError, ValueError, AttributeError):
            pass
        self._save(data)
        return data

    def _save(self, data: dict[str, Any] | None = None) -> None:
        data = data if data is not None else self.data
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    @property
    def signed_in(self) -> bool:
        return bool(self.data.get("token") and self.data.get("base"))

    def status(self) -> dict[str, Any]:
        link = {k: v for k, v in self.link.items() if k != "id"}
        return {"signed_in": self.signed_in, "server": self.data.get("name") if self.signed_in else None, "link": link}

    def sign_out(self) -> None:
        for k in ("token", "base", "name", "machine"):
            self.data.pop(k, None)
        self._save()
        self.streams.clear()
        log.info("Plex: signed out")

    def headers(self, token: str | None = None) -> dict[str, str]:
        h = {"Accept": "application/json", "X-Plex-Client-Identifier": self.data["client_id"],
             "X-Plex-Product": APP_NAME, "X-Plex-Version": __version__, "X-Plex-Platform": "Chrome",
             "X-Plex-Device": "Windows", "X-Plex-Device-Name": f"{APP_NAME} hub"}
        token = token or self.data.get("token")
        if token:
            h["X-Plex-Token"] = token
        return h

    # ------------------------------------------------------------ signing in with a code (plex.tv/link)
    async def link_start(self) -> dict[str, Any]:
        try:
            async with self.session.post("https://plex.tv/api/v2/pins?strong=false", headers=self.headers(""),
                                         timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status >= 400:
                    raise TVError(f"plex.tv didn't give a code (error {r.status}). Try again in a minute")
                pin = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise TVError("Couldn't reach plex.tv. Check that this computer is online") from err
        self.link = {"state": "waiting", "code": pin["code"], "id": pin["id"], "expires": time.time() + LINK_TTL}
        if self._link_task:
            self._link_task.cancel()
        self._link_task = asyncio.create_task(self._link_wait(pin["id"]))
        return self.status()

    async def _link_wait(self, pin_id: int) -> None:
        try:
            token = None
            while time.time() < self.link.get("expires", 0):
                await asyncio.sleep(2)
                try:
                    async with self.session.get(f"https://plex.tv/api/v2/pins/{pin_id}", headers=self.headers(""),
                                                timeout=aiohttp.ClientTimeout(total=10)) as r:
                        token = (await r.json(content_type=None)).get("authToken") if r.status == 200 else None
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    continue
                if token:
                    break
            if not token:
                self.link = {"state": "expired"}
                return
            self.link = {"state": "finding"}
            base, name, server_token = await self._pick_server(token)
            self.data.update(token=server_token, base=base, name=name)
            self._save()
            self.link = {"state": "done", "server": name}
            log.info("Plex: signed in with a code; server %s at %s", name, base)
        except asyncio.CancelledError:
            raise
        except TVError as err:
            self.link = {"state": "error", "error": str(err)}
        except Exception as err:  # noqa: BLE001
            log.exception("Plex sign-in failed")
            self.link = {"state": "error", "error": f"Signing in failed: {err}"}

    async def _resources(self, token: str) -> list[dict[str, Any]]:
        async with self.session.get("https://clients.plex.tv/api/v2/resources?includeHttps=1&includeRelay=1",
                                    headers=self.headers(token), timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status == 401:
                raise TVError("Plex says the sign-in is no longer valid. Sign in again")
            r.raise_for_status()
            data = await r.json(content_type=None)
        return data if isinstance(data, list) else []

    async def _pick_server(self, token: str) -> tuple[str, str, str]:
        """The account's own server, by its home-network address when it has one."""
        servers = [x for x in await self._resources(token) if "server" in (x.get("provides") or "")]
        servers.sort(key=lambda x: not x.get("owned"))
        for srv in servers:
            conns = srv.get("connections") or []
            local = [c for c in conns if c.get("local") and not c.get("relay") and _private(c.get("address"))]
            urls = [f"http://{c['address']}:{c['port']}" for c in local]
            urls += [c["uri"] for c in conns if c.get("uri") and not c.get("relay")]
            srv_token = srv.get("accessToken") or token
            for url in dict.fromkeys(urls):
                try:
                    async with self.session.get(url + "/identity", headers=self.headers(srv_token),
                                                timeout=aiohttp.ClientTimeout(total=4)) as r:
                        if r.status == 200:
                            return url, srv.get("name") or "Plex", srv_token
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    continue
        raise TVError("Signed in, but no Plex server on this account answered on the home network")

    # ------------------------------------------------------------ the library
    def _need(self) -> None:
        if not self.signed_in:
            raise TVError("Sign in to Plex first")

    async def get(self, path: str, timeout: float = 10) -> dict[str, Any]:
        self._need()
        try:
            async with self.session.get(self.data["base"].rstrip("/") + path, headers=self.headers(),
                                        timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                if r.status == 401:
                    raise TVError("Plex says the sign-in is no longer valid. Sign in again")
                if r.status == 404:
                    raise TVError("Plex couldn't find that")
                if r.status >= 400:
                    raise TVError(f"The Plex server answered with an error ({r.status})")
                data = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise TVError(f"The Plex server ({self.data.get('name')}) isn't answering. Is Plex running?") from err
        return (data or {}).get("MediaContainer") or {}

    @staticmethod
    def _items(mc: dict[str, Any]) -> list[dict[str, Any]]:
        return [item(m) for m in mc.get("Metadata") or [] if m.get("type") in TYPES]

    async def libraries(self) -> list[dict[str, Any]]:
        mc = await self.get("/library/sections")
        libs = [{"key": str(d.get("key")), "title": d.get("title"), "type": d.get("type"), "count": None}
                for d in mc.get("Directory") or [] if d.get("type") in ("movie", "show")]

        async def count(lib: dict[str, Any]) -> None:
            try:
                c = await self.get(f"/library/sections/{lib['key']}/all?X-Plex-Container-Start=0&X-Plex-Container-Size=0")
                lib["count"] = c.get("totalSize")
            except TVError:
                pass
        await asyncio.gather(*(count(x) for x in libs))
        return libs

    async def home(self) -> dict[str, Any]:
        size = "X-Plex-Container-Start=0&X-Plex-Container-Size=24"
        deck, recent = await asyncio.gather(self.get(f"/library/onDeck?{size}"),
                                            self.get(f"/library/recentlyAdded?{size}"), return_exceptions=True)
        if isinstance(deck, TVError) and isinstance(recent, TVError):
            raise deck
        pick = lambda res: [] if isinstance(res, BaseException) else self._items(res)  # noqa: E731
        return {"on_deck": pick(deck), "recent": pick(recent)}

    async def filters(self, key: str) -> dict[str, Any]:
        """What a library can be narrowed by: its genres, age ratings, decades and picture sizes."""
        if not key.isdigit():
            raise TVError("Not a library")

        async def values(field: str) -> list[dict[str, str]]:
            try:
                mc = await self.get(f"/library/sections/{key}/{field}")
            except TVError:
                return []
            return [{"value": str(d.get("key")), "label": d.get("title") or str(d.get("key"))}
                    for d in mc.get("Directory") or [] if d.get("key") is not None and d.get("title") != "None"]

        genre, rating, decade, resolution = await asyncio.gather(
            *(values(f) for f in ("genre", "contentRating", "decade", "resolution")))
        return {"genre": genre, "contentRating": rating, "decade": decade, "resolution": resolution,
                "sorts": [{"value": v, "label": label} for v, label in SORTS]}

    async def library(self, key: str, start: int = 0, sort: str = "titleSort",
                      filters: dict[str, str] | None = None, kind: str | None = None) -> dict[str, Any]:
        if not key.isdigit():
            raise TVError("Not a library")
        sort = sort if sort in dict(SORTS) else "titleSort"
        query = f"sort={sort}"
        for field, value in (filters or {}).items():
            if field == "unwatched":
                if value in ("1", "true"):
                    # A show counts as unwatched while it has an episode left to see.
                    query += "&unwatchedLeaves=1" if kind == "show" else "&unwatched=1"
            elif field in FILTER_FIELDS and value and FILTER_VALUE.fullmatch(value):
                query += f"&{field}={value}"   # Plex hands out these values already encoded ("18%2B")
        mc = await self.get(f"/library/sections/{key}/all?{query}"
                            f"&X-Plex-Container-Start={max(0, int(start))}&X-Plex-Container-Size={PAGE}")
        return {"items": self._items(mc), "total": mc.get("totalSize"), "start": start}

    async def children(self, key: str) -> dict[str, Any]:
        """A show's seasons, or a season's episodes; with the parent itself."""
        if not key.isdigit():
            raise TVError("Not a title")
        parent, kids = await asyncio.gather(self.get(f"/library/metadata/{key}"),
                                            self.get(f"/library/metadata/{key}/children"))
        meta = parent.get("Metadata") or [{}]
        return {"parent": item(meta[0]) if meta[0] else None, "items": self._items(kids)}

    async def search(self, query: str) -> list[dict[str, Any]]:
        query = " ".join(query.split())[:80]
        if not query:
            return []
        mc = await self.get(f"/hubs/search?query={quote(query)}&limit=20")
        out: list[dict[str, Any]] = []
        for hub in mc.get("Hub") or []:
            out += [item(m) for m in hub.get("Metadata") or [] if m.get("type") in ("movie", "show", "episode")]
        return out

    async def photo(self, path: str, width: int, height: int) -> tuple[bytes, str]:
        """A poster or backdrop, scaled by the server."""
        self._need()
        if not path.startswith("/library/") or ".." in path:
            raise TVError("Not a Plex picture")
        q = urlencode({"width": width, "height": height, "minSize": 1, "upscale": 1, "url": path})
        async with self.session.get(f"{self.data['base'].rstrip('/')}/photo/:/transcode?{q}", headers=self.headers(),
                                    timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status != 200:
                raise TVError("No picture")
            return await r.read(), r.headers.get("Content-Type", "image/jpeg")

    async def metadata(self, key: str) -> dict[str, Any]:
        if not key.isdigit():
            raise TVError("Not a title")
        meta = (await self.get(f"/library/metadata/{key}")).get("Metadata") or []
        if not meta:
            raise TVError("Plex couldn't find that title")
        return meta[0]

    # ------------------------------------------------------------ Plex apps on the TVs
    async def players(self) -> list[dict[str, Any]]:
        """Plex apps signed in to this account that take commands (cached for a minute)."""
        if time.monotonic() - self._players[0] < 60:
            return self._players[1]
        found: list[dict[str, Any]] = []
        try:
            for r in await self._resources(self.data["token"]):
                if "player" not in (r.get("provides") or ""):
                    continue
                local = [c for c in r.get("connections") or [] if c.get("local") and c.get("address")]
                found.append({"id": r.get("clientIdentifier"), "name": r.get("name") or "", "product": r.get("product"),
                              "address": local[0]["address"] if local else None, "present": r.get("presence")})
        except (aiohttp.ClientError, asyncio.TimeoutError, TVError) as err:
            log.info("Plex: couldn't list the account's players: %s", err)
        self._players = (time.monotonic(), found)
        return found

    async def _play_queue(self, key: str) -> int:
        machine = self.data.get("machine")
        if not machine:
            machine = (await self.get("/identity")).get("machineIdentifier")
            self.data["machine"] = machine
            self._save()
        q = urlencode({"type": "video", "uri": f"server://{machine}/com.plexapp.plugins.library/library/metadata/{key}",
                       "shuffle": 0, "repeat": 0, "continuous": 1, "own": 1})
        async with self.session.post(f"{self.data['base'].rstrip('/')}/playQueues?{q}", headers=self.headers(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as r:
            data = await r.json(content_type=None) if r.status < 400 else {}
        queue = (data.get("MediaContainer") or {}).get("playQueueID")
        if not isinstance(queue, int):
            raise TVError("The Plex server couldn't queue that title")
        return queue

    async def play_in_app(self, player: dict[str, Any], key: str, offset_ms: int) -> None:
        """Tell the TV's Plex app to play the title. The command goes through the Plex server,
        which passes it on to apps that keep a connection to it (Plex for LG)."""
        from urllib.parse import urlparse
        queue = await self._play_queue(key)
        base = urlparse(self.data["base"])
        self._command += 1
        q = urlencode({"key": f"/library/metadata/{key}", "offset": max(0, int(offset_ms)),
                       "machineIdentifier": self.data["machine"], "address": base.hostname,
                       "port": base.port or (443 if base.scheme == "https" else 32400), "protocol": base.scheme,
                       "containerKey": f"/playQueues/{queue}?own=1&window=200", "type": "video",
                       "providerIdentifier": "com.plexapp.plugins.library", "commandID": self._command,
                       "token": self.data["token"]})
        headers = {**self.headers(), "X-Plex-Target-Client-Identifier": player["id"]}
        try:
            async with self.session.get(f"{self.data['base'].rstrip('/')}/player/playback/playMedia?{q}",
                                        headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as r:
                text = await r.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise TVError("Plex on the TV didn't answer. Open the Plex app on the TV and try again") from err
        code = re.search(r'code="?(\d+)', text)
        if r.status >= 400 or (code and code.group(1) != "200"):
            raise TVError("Plex on the TV didn't take it. Open the Plex app on the TV and try again")

    # ------------------------------------------------------------ streams for Google Cast
    def new_stream(self, key: str, offset_ms: int) -> tuple[str, str]:
        """A stream id and the path (under /plex/stream/{id}/) that starts an HLS stream of the title."""
        now = time.monotonic()
        for sid in [s for s, v in self.streams.items() if now - v["at"] > STREAM_TTL]:
            self.streams.pop(sid, None)
        sid = secrets.token_urlsafe(16)
        session = uuid.uuid4().hex
        self.streams[sid] = {"at": now, "session": session}
        q = {"path": f"/library/metadata/{key}", "mediaIndex": 0, "partIndex": 0, "protocol": "hls",
             "offset": max(0, int(offset_ms / 1000)), "fastSeek": 1, "directPlay": 0, "directStream": 1,
             "directStreamAudio": 1, "videoQuality": 100, "maxVideoBitrate": 20000, "videoResolution": "1920x1080",
             "subtitleSize": 100, "audioBoost": 100, "location": "lan", "autoAdjustQuality": 0,
             "session": session, "X-Plex-Session-Identifier": session,
             "X-Plex-Client-Identifier": self.data["client_id"], "X-Plex-Product": APP_NAME,
             "X-Plex-Platform": "Chrome", "X-Plex-Device": "Chromecast",
             "X-Plex-Client-Profile-Extra": "add-transcode-target(type=videoProfile&context=streaming"
                                            "&protocol=hls&container=mpegts&videoCodec=h264&audioCodec=aac,mp3)"}
        return sid, "video/:/transcode/universal/start.m3u8?" + urlencode(q)

    def stream_target(self, sid: str, tail: str, query: str) -> str | None:
        """The Plex URL a TV's request for a stream maps to; None when the stream is not ours."""
        stream = self.streams.get(sid)
        if stream is None or not self.signed_in or time.monotonic() - stream["at"] > STREAM_TTL:
            return None
        if not tail.startswith("video/:/transcode/universal/") or ".." in tail:
            return None
        return f"{self.data['base'].rstrip('/')}/{tail}" + (f"?{query}" if query else "")
