"""Barramento de eventos: guarda os últimos itens e repassa pra todas as abas do painel abertas."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any


class EventBus:
    def __init__(self, chat_size: int = 300, activity_size: int = 100):
        self.chat: deque[dict[str, Any]] = deque(maxlen=chat_size)
        self.activity: deque[dict[str, Any]] = deque(maxlen=activity_size)
        self.connections: dict[str, dict[str, Any]] = {}
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def snapshot(self) -> dict[str, Any]:
        return {
            "kind": "snapshot",
            "chat": list(self.chat),
            "activity": list(self.activity),
            "connections": self.connections,
        }

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        if kind == "chat":
            self.chat.append(event)
        elif kind == "activity":
            self.activity.append(event)
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def publish_threadsafe(self, event: dict[str, Any]) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(self.publish, event)

    def set_connection(self, key: str, **fields: Any) -> None:
        """Estado das conexões (chat da Twitch, webhook da Kick, túnel)."""
        current = {**self.connections.get(key, {}), **fields}
        self.connections[key] = current
        self.publish({"kind": "connection", "key": key, "state": dict(current)})

    def set_connection_threadsafe(self, key: str, **fields: Any) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(lambda: self.set_connection(key, **fields))
