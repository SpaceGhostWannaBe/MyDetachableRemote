"""Google Cast (Chromecast built-in) - volume, mute, playback and now-playing info.

Many TVs have Cast built in (LG 2025+, Sony, TCL, Hisense, Vizio, Philips, ...),
so this driver complements the brand driver with rich now-playing details."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import aiohttp

from . import base
from .base import Driver, Offline, TVError


MEDIA_RECEIVER = "CC1AD845"  # Google's Default Media Receiver


def _ago(seconds: float) -> str:
    """How long ago the TV's Cast side started, in words: it restarts when the TV wakes from deep sleep."""
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min ago"
    return f"{hours // 24} days ago"


def _patch_pychromecast() -> None:
    """Status messages without a 'volume' block make pychromecast report 100 %.
    Carry the previous volume forward instead."""
    from pychromecast.controllers import receiver

    ctrl = receiver.ReceiverController
    if getattr(ctrl, "_tvc_patched", False):
        return
    original = ctrl._process_get_status

    def process(self: Any, data: dict) -> None:
        status = data.get("status") or {}
        prev = self.status
        if "volume" not in status and prev is not None:
            status = {**status, "volume": {"level": prev.volume_level, "muted": prev.volume_muted,
                                           "controlType": prev.volume_control_type}}
            data = {**data, "status": status}
        return original(self, data)

    ctrl._process_get_status = process
    ctrl._tvc_patched = True


class CastDriver(Driver):
    key = "cast"
    label = "Google Cast"
    caps = frozenset({base.VOLUME, base.VOLUME_SET, base.MUTE, base.MEDIA, base.NOW_PLAYING, base.PLAY_AUDIO, base.PLAY_VIDEO,
                      base.STATUS})

    def __init__(self, record: dict[str, Any], ctx: base.Context) -> None:
        super().__init__(record, ctx)
        self.cast = None
        self._last_attempt = 0.0
        self._loop = asyncio.get_running_loop()
        self._source: str | None = None   # who TV Commander last played for ("Plex"): names the Cast player

    def supported_keys(self) -> set[str]:
        return set()

    def _connect_blocking(self):
        import pychromecast

        _patch_pychromecast()
        try:
            cast_uuid = uuid.UUID(self.info.get("uuid", ""))
        except ValueError:
            cast_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, self.host)
        cast = pychromecast.get_chromecast_from_host(
            (self.host, int(self.info.get("port", 8009)), cast_uuid,
             self.info.get("model"), self.info.get("name")),
            tries=1, timeout=5, retry_wait=5,
        )
        try:
            cast.wait(timeout=8)
        except Exception:
            cast.disconnect(timeout=1)
            raise
        if cast.status is None:
            cast.disconnect(timeout=1)
            raise Offline("Cast is not reachable")
        return cast

    async def _connect(self):
        if self.cast is not None:
            return self.cast
        async with self._lock:
            if self.cast is not None:
                return self.cast
            self._last_attempt = time.monotonic()
            try:
                cast = await asyncio.to_thread(self._connect_blocking)
            except Exception as err:
                self.set_status("offline", "Not reachable")
                raise Offline("Google Cast is not reachable on this TV") from err
            cast.register_status_listener(self)
            cast.media_controller.register_status_listener(self)
            self.cast = cast
            self.set_status("ready")
            self._refresh()
            return cast

    # pychromecast listener interface (called from its socket thread)
    def new_cast_status(self, status: Any) -> None:
        self._loop.call_soon_threadsafe(self._refresh)

    def new_media_status(self, status: Any) -> None:
        self._loop.call_soon_threadsafe(self._refresh)

    def load_media_failed(self, item: int, error_code: int) -> None:
        pass

    def _refresh(self) -> None:
        cast = self.cast
        if cast is None:
            return
        st = cast.status
        if st is not None:
            self.state["volume"] = round((st.volume_level or 0) * 100)
            self.state["volume_max"] = 100
            self.state["muted"] = st.volume_muted
            if st.display_name and st.display_name not in ("Backdrop",):
                # Google's player is only a player: say what it is playing for.
                mine = getattr(st, "app_id", None) == MEDIA_RECEIVER and self._source
                self.state["app"] = self._source if mine else st.display_name
            else:
                self.state.pop("app", None)
        ms = cast.media_controller.status
        if ms is not None and ms.player_state not in (None, "UNKNOWN", "IDLE"):
            images = getattr(ms, "images", None) or []
            self.state["media"] = {
                "state": {"PLAYING": "playing", "PAUSED": "paused", "BUFFERING": "buffering"}.get(
                    ms.player_state, ms.player_state.lower()),
                "title": ms.title,
                "subtitle": ms.artist or ms.series_title or ms.album_name,
                "image": images[0].url if images else None,
                "position": ms.adjusted_current_time,
                "duration": ms.duration,
                "app": self.state.get("app"),
            }
        else:
            self.state.pop("media", None)
        self.changed()

    async def poll(self) -> None:
        if self.cast is None and time.monotonic() - self._last_attempt > 45:
            try:
                await self._connect()
            except TVError:
                pass

    async def _run(self, fn, *args: Any) -> Any:
        cast = await self._connect()
        try:
            return await asyncio.to_thread(fn, cast, *args)
        except Exception as err:
            raise TVError(f"Cast command failed: {err}") from err

    async def volume_step(self, up: bool) -> None:
        await self._run(lambda c: c.volume_up(0.02) if up else c.volume_down(0.02))

    async def set_volume(self, level: int) -> None:
        await self._run(lambda c: c.set_volume(max(0, min(100, int(level))) / 100))

    async def set_mute(self, mute: bool | None) -> None:
        if mute is None:
            mute = not bool(self.state.get("muted"))
        await self._run(lambda c: c.set_volume_muted(bool(mute)))

    async def media(self, action: str) -> None:
        if "media" not in self.state:
            raise TVError("Nothing is playing through Cast")

        def do(c: Any) -> None:
            mc = c.media_controller
            mc.update_status()
            if action == "PLAY_PAUSE":
                (mc.pause if mc.status.player_state == "PLAYING" else mc.play)()
            elif action == "PLAY":
                mc.play()
            elif action == "PAUSE":
                mc.pause()
            elif action == "STOP":
                mc.stop()
            elif action == "REWIND":
                mc.seek(max(0, (mc.status.adjusted_current_time or 0) - 10))
            elif action == "FAST_FORWARD":
                mc.seek((mc.status.adjusted_current_time or 0) + 30)
            elif action == "NEXT":
                mc.queue_next()
            elif action == "PREV":
                mc.queue_prev()

        await self._run(do)

    async def get_status(self) -> list[dict[str, Any]]:
        """What the TV's Cast side reports: its name, software, how long it has been up, what it is running."""
        rows: list[list[str]] = []
        st = self.cast.status if self.cast is not None else None
        if st is not None:
            if st.display_name and st.display_name != "Backdrop":
                rows.append(["Cast app", st.display_name])
            if st.status_text:
                rows.append(["Cast status", st.status_text])
            if st.is_stand_by is not None:
                rows.append(["Cast standby", "Yes" if st.is_stand_by else "No"])
        try:
            url = f"http://{self.host}:8008/setup/eureka_info?options=detail&params=name,build_info,device_info,net"
            async with self.ctx.session.get(url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                info = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            info = None
        if isinstance(info, dict):
            up = info.get("uptime")
            for label, value in (
                ("Cast name", info.get("name")),
                ("Cast software", info.get("cast_build_revision")),
                ("Cast update waiting", {True: "Yes", False: "No"}.get(info.get("has_update"))),
                ("On since", _ago(up) if isinstance(up, (int, float)) else None),
                ("Wired network", {True: "Connected", False: "Not connected"}.get(info.get("ethernet_connected"))),
            ):
                if value:
                    rows.append([label, str(value)[:120]])
        return [{"title": "Google Cast", "items": rows}] if rows else []

    @staticmethod
    def _open_player(c: Any) -> None:
        if c.app_id != MEDIA_RECEIVER:
            try:
                c.start_app(MEDIA_RECEIVER, timeout=10)
            except Exception as err:
                # Some TVs (Vizio) answer USER_PENDING_AUTHORIZATION and wait for a yes on screen.
                raise TVError("The TV didn't open its Cast player. Look at the TV screen: it may be "
                              "asking you to allow casting") from err

    async def play_audio(self, url: str, title: str, content_type: str = "audio/mpeg") -> None:
        """Play a clip in the Default Media Receiver. It replaces whatever the TV was showing."""
        def do(c: Any) -> None:
            self._open_player(c)
            self._source = None
            c.media_controller.play_media(url, content_type, title=title, stream_type="BUFFERED")

        await self._play(do)

    async def play_video(self, url: str, content_type: str, title: str, subtitle: str | None = None,
                         image: str | None = None) -> None:
        """Play a video stream (Plex's HLS) in the Default Media Receiver."""
        metadata = {"metadataType": 0, "title": title}
        if subtitle:
            metadata["subtitle"] = subtitle
        if image:
            metadata["images"] = [{"url": image}]

        def do(c: Any) -> None:
            self._open_player(c)
            self._source = "Plex"
            c.media_controller.play_media(url, content_type, title=title, thumb=image, metadata=metadata,
                                          stream_type="BUFFERED")

        await self._play(do)

    async def _play(self, do) -> None:
        cast = await self._connect()
        try:
            await asyncio.to_thread(do, cast)
        except TVError:
            raise
        except Exception as err:
            raise TVError(f"Cast command failed: {err}") from err

    async def close(self) -> None:
        cast, self.cast = self.cast, None
        if cast is not None:
            await asyncio.to_thread(cast.disconnect, 2)
