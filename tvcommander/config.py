"""Persistent storage for known TVs, pairing credentials and settings."""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    """Folder that holds devices.json, pairing keys and certificates."""
    if os.environ.get("TVCOMMANDER_HOME"):
        path = Path(os.environ["TVCOMMANDER_HOME"])
    elif sys.platform == "win32":
        path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TVCommander"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "TVCommander"
    else:
        path = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "tvcommander"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Store:
    """A small JSON document: {"client_id", "devices": {id: record}, "settings": {}}.

    A device record looks like:
        {
          "id": "tv-1a2b3c4d", "name": "Living Room", "custom_name": None,
          "host": "192.168.1.29", "mac": "aa:bb:cc:dd:ee:ff",
          "brand": "LG", "model": "55UA7500ZUA", "ids": ["uuid:...", ...],
          "protocols": {"webos": {...}, "cast": {...}, "dlna": {...}},
          "credentials": {"webos": {"client_key": "..."}},
        }
    """

    def __init__(self, path: Path | None = None) -> None:
        self.dir = config_dir()
        self.path = path or self.dir / "devices.json"
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {"client_id": None, "devices": {}, "settings": {}}
        self.load()
        if not self.data.get("client_id"):
            self.data["client_id"] = "tvcommander-" + uuid.uuid4().hex[:12]
            self.save()

    @property
    def devices(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("devices", {})

    @property
    def client_id(self) -> str:
        return self.data["client_id"]

    def load(self) -> None:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except (OSError, ValueError):
                # Keep a copy of a damaged file instead of silently losing pairings.
                backup = self.path.with_suffix(".broken.json")
                try:
                    self.path.replace(backup)
                except OSError:
                    pass

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
