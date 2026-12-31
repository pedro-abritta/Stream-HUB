"""Guarda os tokens de cada plataforma num arquivo JSON local (tokens.json)."""

import json
import threading
from pathlib import Path
from typing import Any


class TokenStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, platform: str) -> dict[str, Any] | None:
        with self._lock:
            value = self._data.get(platform)
            return dict(value) if value else None

    def set(self, platform: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._data[platform] = value
            self._save()

    def update(self, platform: str, **fields: Any) -> None:
        with self._lock:
            current = self._data.get(platform) or {}
            current.update(fields)
            self._data[platform] = current
            self._save()

    def clear(self, platform: str) -> None:
        with self._lock:
            self._data.pop(platform, None)
            self._save()
