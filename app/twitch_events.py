"""Chat e alertas da Twitch via EventSub WebSocket (não precisa de URL pública)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

import websockets

from .bus import EventBus
from .events import twitch_event
from .platforms.base import NotConnected, PlatformError
from .platforms.twitch import Twitch

EVENTSUB_URL = "wss://eventsub.wss.twitch.tv/ws"

# (tipo, versão, nome amigável, obrigatório)
SUBSCRIPTIONS = [
    ("channel.chat.message", "1", "chat", True),
    ("channel.follow", "2", "follows", False),
    ("channel.subscribe", "1", "subs", False),
    ("channel.subscription.message", "1", "resubs", False),
    ("channel.subscription.gift", "1", "subs presenteados", False),
    ("channel.cheer", "1", "bits", False),
    ("channel.raid", "1", "raids", False),
    ("stream.online", "1", "início da live", False),
    ("stream.offline", "1", "fim da live", False),
]


def _condition(sub_type: str, uid: str) -> dict[str, str]:
    if sub_type == "channel.chat.message":
        return {"broadcaster_user_id": uid, "user_id": uid}
    if sub_type == "channel.follow":
        return {"broadcaster_user_id": uid, "moderator_user_id": uid}
    if sub_type == "channel.raid":
        return {"to_broadcaster_user_id": uid}
    return {"broadcaster_user_id": uid}


class TwitchEventSub:
    def __init__(
        self,
        twitch: Twitch,
        bus: EventBus,
        on_ready: Callable[[], Awaitable[None]] | None = None,
        on_lost: Callable[[], None] | None = None,
    ):
        self.twitch = twitch
        self.bus = bus
        self.on_ready = on_ready  # depois de conectar e inscrever (ex.: buscar follows perdidos)
        self.on_lost = on_lost    # quando a conexão cai ou é encerrada
        self.connected = False
        self.active: set[str] = set()  # tipos de evento inscritos com sucesso
        self._task: asyncio.Task | None = None

    def listening_to(self, sub_type: str) -> bool:
        return self.connected and sub_type in self.active

    def _set_lost(self) -> None:
        if self.connected and self.on_lost:
            self.on_lost()
        self.connected = False

    def restart(self) -> None:
        """Chame depois de conectar/desconectar a conta."""
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # ------------------------------------------------------------
    async def _run(self) -> None:
        backoff = 1
        while True:
            if not self.twitch.is_connected():
                self.bus.set_connection("twitch_chat", status="off", detail="Twitch não conectada")
                return
            ws = None
            try:
                self.bus.set_connection("twitch_chat", status="connecting", detail="conectando…")
                ws, session_id, keepalive = await self._open(EVENTSUB_URL)
                warnings = await self._subscribe_all(session_id)
                detail = "conectado" + (f" · sem: {', '.join(warnings)}" if warnings else "")
                self.bus.set_connection("twitch_chat", status="ok", detail=detail)
                self.connected = True
                if self.on_ready:
                    # Em paralelo: os eventos ao vivo continuam chegando enquanto busca o que perdeu.
                    asyncio.create_task(self.on_ready())
                backoff = 1
                while True:
                    reconnect_url = await self._pump(ws, keepalive)
                    # A Twitch pediu pra trocar de servidor: abre o novo antes de fechar o antigo,
                    # assim as inscrições são mantidas.
                    new_ws, _, keepalive = await self._open(reconnect_url)
                    await ws.close()
                    ws = new_ws
            except asyncio.CancelledError:
                raise
            except NotConnected as exc:
                self.bus.set_connection("twitch_chat", status="off", detail=str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                self.bus.set_connection("twitch_chat", status="error", detail=f"reconectando em {backoff}s ({str(exc)[:120]})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
            finally:
                self._set_lost()
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:  # noqa: BLE001
                        pass

    async def _open(self, url: str) -> tuple[Any, str, int]:
        ws = await websockets.connect(url, open_timeout=15, ping_interval=None, max_size=2**20)
        welcome = json.loads(await asyncio.wait_for(ws.recv(), 15))
        if welcome.get("metadata", {}).get("message_type") != "session_welcome":
            await ws.close()
            raise PlatformError("EventSub não mandou boas-vindas")
        session = welcome["payload"]["session"]
        return ws, session["id"], int(session.get("keepalive_timeout_seconds") or 10)

    async def _pump(self, ws: Any, keepalive: int) -> str:
        """Lê mensagens até a Twitch pedir reconexão (devolve a URL nova)."""
        while True:
            raw = await asyncio.wait_for(ws.recv(), keepalive + 10)
            msg = json.loads(raw)
            mtype = msg.get("metadata", {}).get("message_type")
            if mtype == "notification":
                sub_type = msg["metadata"].get("subscription_type", "")
                event = twitch_event(sub_type, msg.get("payload", {}).get("event") or {})
                if event:
                    self.bus.publish(event)
            elif mtype == "session_reconnect":
                return msg["payload"]["session"]["reconnect_url"]
            elif mtype == "revocation":
                sub = msg.get("payload", {}).get("subscription", {})
                self.bus.set_connection("twitch_chat", status="error", detail=f"inscrição revogada: {sub.get('type')} ({sub.get('status')})")

    async def _subscribe_all(self, session_id: str) -> list[str]:
        uid = ((self.twitch.token() or {}).get("user") or {}).get("id")
        if not uid:
            raise NotConnected("Usuário da Twitch desconhecido. Conecte de novo.")
        warnings = []
        self.active = set()
        for sub_type, version, friendly, required in SUBSCRIPTIONS:
            resp = await self.twitch.request(
                "POST",
                "/eventsub/subscriptions",
                json={
                    "type": sub_type,
                    "version": version,
                    "condition": _condition(sub_type, uid),
                    "transport": {"method": "websocket", "session_id": session_id},
                },
            )
            if resp.status_code in (200, 202, 409):
                self.active.add(sub_type)
                continue
            if required:
                raise PlatformError(f"não consegui assinar o chat ({resp.status_code}): {resp.text[:150]}")
            warnings.append(friendly)
        return warnings
