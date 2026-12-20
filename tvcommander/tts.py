"""Text to speech for "Speak on the TV": Lemonade Server (kokoro) makes the clip, the hub serves it,
and the TV plays it through Google Cast.

Lemonade runs on the same computer as the hub. Change where it is with TVCOMMANDER_TTS_URL
(an OpenAI-compatible base URL) and the model with TVCOMMANDER_TTS_MODEL.

Another voice can take Lemonade's place with use_backend(): the Android app uses the phone's own
text-to-speech that way."""

from __future__ import annotations

import os
import secrets
import time
from collections import OrderedDict
from typing import Awaitable, Callable

import aiohttp

from .drivers import TVError

TTS_URL = os.environ.get("TVCOMMANDER_TTS_URL", "http://127.0.0.1:13305/api/v1").rstrip("/")
TTS_MODEL = os.environ.get("TVCOMMANDER_TTS_MODEL", "kokoro-v1")
MAX_CHARS = 500
KEEP_CLIPS = 20
CLIP_TTL = 15 * 60  # seconds a clip stays available to the TV

# kokoro voices, (id, label). The first is the default.
VOICES = [
    ("af_heart", "Heart (US, female)"),
    ("af_bella", "Bella (US, female)"),
    ("am_michael", "Michael (US, male)"),
    ("am_fenrir", "Fenrir (US, male)"),
    ("bf_emma", "Emma (UK, female)"),
    ("bm_george", "George (UK, male)"),
]
VOICE_IDS = {v for v, _ in VOICES}


# File extension -> content type, for the clip formats a voice can make.
CLIP_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav"}

# A replacement voice: (text, voice id) -> audio bytes in the format named by _backend_format.
Backend = Callable[[str, "str | None"], Awaitable[bytes]]
_backend: Backend | None = None
_backend_format = "mp3"


def use_backend(backend: Backend, voices: list[tuple[str, str]], fmt: str = "mp3") -> None:
    """Make clips with backend instead of Lemonade. voices lists (id, label), the default first."""
    global _backend, _backend_format
    if fmt not in CLIP_TYPES:
        raise ValueError(f"Unknown clip format {fmt}")
    _backend, _backend_format = backend, fmt
    VOICES[:] = voices
    VOICE_IDS.clear()
    VOICE_IDS.update(v for v, _ in voices)


def clip_format() -> str:
    """The file extension of the clips synthesize() makes."""
    return _backend_format


class Clips:
    """The last few spoken clips, kept in memory for the TV to fetch."""

    def __init__(self) -> None:
        self._clips: OrderedDict[str, tuple[float, bytes]] = OrderedDict()

    def add(self, audio: bytes) -> str:
        clip_id = secrets.token_urlsafe(12)
        self._clips[clip_id] = (time.monotonic(), audio)
        while len(self._clips) > KEEP_CLIPS:
            self._clips.popitem(last=False)
        return clip_id

    def get(self, clip_id: str) -> bytes | None:
        item = self._clips.get(clip_id)
        if item is None or time.monotonic() - item[0] > CLIP_TTL:
            return None
        return item[1]


async def synthesize(session: aiohttp.ClientSession, text: str, voice: str | None = None) -> bytes:
    text = " ".join(text.split())
    if not text:
        raise TVError("Type something to say")
    if len(text) > MAX_CHARS:
        raise TVError(f"That's too long to say: keep it under {MAX_CHARS} characters")
    if _backend is not None:
        audio = await _backend(text, voice if voice in VOICE_IDS else (VOICES[0][0] if VOICES else None))
        if not audio:
            raise TVError("The voice made no audio")
        return audio
    body = {"model": TTS_MODEL, "voice": voice if voice in VOICE_IDS else VOICES[0][0],
            "input": text, "response_format": "mp3"}
    try:
        async with session.post(f"{TTS_URL}/audio/speech", json=body,
                                timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status != 200:
                raise TVError(f"The voice server couldn't make the audio (error {resp.status})")
            audio = await resp.read()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise TVError("The voice server (Lemonade) isn't running on the desktop") from err
    if not audio:
        raise TVError("The voice server sent back no audio")
    return audio
