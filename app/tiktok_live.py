"""Chat, presentes, follows e espectadores da live do TikTok.

O TikTok não tem API oficial pra ler a live, então isto usa a biblioteca TikTokLive
(não oficial): ela entra na sua live como um espectador e repassa os eventos.
Só leitura: título, jogo e chave de transmissão continuam sendo mexidos no próprio TikTok.

Não precisa de login: basta o @ do canal no .env (TIKTOK_USERNAME).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

from .bus import EventBus
from .events import activity

log = logging.getLogger("streamhub.tiktok")

OFFLINE_CHECK_SECONDS = 45   # de quanto em quanto tempo olha se a live começou
RETRY_MAX_SECONDS = 120      # espera máxima entre tentativas depois de erro


def _iso(ts: float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _user_name(user: Any) -> str | None:
    if not user:
        return None
    return getattr(user, "nickname", None) or getattr(user, "display_id", None) or None


def _roles(event: Any, host_id: int | None) -> list[str]:
    roles: list[str] = []
    user = getattr(event, "user", None)
    ident = getattr(event, "user_identity", None)
    if host_id and user and getattr(user, "id", None) == host_id:
        roles.append("streamer")
    if ident is not None:
        if getattr(ident, "is_moderator_of_anchor", False):
            roles.append("mod")
        if getattr(ident, "is_subscriber_of_anchor", False):
            roles.append("sub")
    return roles


class TikTokLive:
    name = "tiktok"
    label = "TikTok"

    def __init__(self, bus: EventBus, username: str, sign_api_key: str = ""):
        self.bus = bus
        self.username = username.strip().lstrip("@")
        self.sign_api_key = sign_api_key.strip()
        self._task: asyncio.Task | None = None
        self._client: Any = None
        self._host_id: int | None = None
        self._reset_live()

    def _reset_live(self) -> None:
        self.is_live = False
        self.viewers = 0
        self.likes = 0
        self.started_at: float | None = None
        self.title = ""
        self.error: str | None = None

    # ---------- formato comum que o painel entende ----------
    def is_configured(self) -> bool:
        return bool(self.username)

    def status(self) -> dict[str, Any]:
        return {
            "platform": self.name,
            "label": self.label,
            "configured": self.is_configured(),
            "connected": self.is_configured(),
            "readonly": True,
            "user": {"name": f"@{self.username}"} if self.username else None,
        }

    def info(self) -> dict[str, Any]:
        base = self.status()
        if not self.is_configured():
            return {**base, "info": None, "error": None}
        return {
            **base,
            "info": {
                "title": self.title,
                "category": None,
                "live": {"is_live": self.is_live, "viewers": self.viewers, "started_at": _iso(self.started_at)},
                "likes": self.likes,
            },
            "error": self.error,
        }

    # ---------- ciclo de vida ----------
    def start(self) -> None:
        if not self.is_configured():
            self.bus.set_connection("tiktok", status="off", detail="coloque TIKTOK_USERNAME no .env")
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._close_client()

    async def _close_client(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        try:
            await client.web.close()
        except Exception:  # noqa: BLE001
            pass

    def _set_live(self, live: bool) -> None:
        if live == self.is_live:
            return
        self.is_live = live
        if not live:
            self.viewers = 0
        self.bus.publish({"kind": "status", "platform": "tiktok", "live": live})

    async def _run(self) -> None:
        try:
            from TikTokLive import TikTokLiveClient  # noqa: F401  (só pra checar se está instalada)
            from TikTokLive.client.errors import UserNotFoundError, UserOfflineError
            from TikTokLive.client.web.web_settings import WebDefaults
        except ImportError:
            self.bus.set_connection("tiktok", status="error", detail="biblioteca TikTokLive não instalada (rode o start.ps1 de novo)")
            return

        if self.sign_api_key:
            WebDefaults.tiktok_sign_api_key = self.sign_api_key
        logging.getLogger("TikTokLive").setLevel(logging.CRITICAL)  # o painel já mostra os erros

        backoff = 5
        while True:
            try:
                self.bus.set_connection("tiktok", status="connecting", detail="procurando a live…")
                ended = await self._connect_once()
                backoff = 5
                if ended:
                    self.bus.set_connection("tiktok", status="waiting", detail="live encerrada · esperando a próxima")
                    await asyncio.sleep(OFFLINE_CHECK_SECONDS)
                # caiu no meio da live: tenta de novo na hora
            except asyncio.CancelledError:
                raise
            except UserOfflineError:
                self._set_live(False)
                self.error = None
                self.bus.set_connection("tiktok", status="waiting", detail="offline · o chat conecta sozinho quando a live começar")
                await asyncio.sleep(OFFLINE_CHECK_SECONDS)
            except UserNotFoundError:
                self._set_live(False)
                self.error = f"@{self.username} não encontrado (confira o TIKTOK_USERNAME)"
                self.bus.set_connection("tiktok", status="error", detail=self.error)
                await asyncio.sleep(RETRY_MAX_SECONDS)
            except Exception as exc:  # noqa: BLE001
                self._set_live(False)
                msg = str(exc).split("->", 1)[-1].strip()[:140] or type(exc).__name__
                self.error = None
                self.bus.set_connection("tiktok", status="error", detail=f"tentando de novo em {backoff}s ({msg})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, RETRY_MAX_SECONDS)
            finally:
                await self._close_client()

    async def _connect_once(self) -> bool:
        """Conecta e fica ouvindo. Devolve True se a live acabou, False se a conexão caiu."""
        from TikTokLive import TikTokLiveClient
        from TikTokLive.events import (
            CommentEvent,
            FollowEvent,
            GiftEvent,
            LikeEvent,
            LiveEndEvent,
            RoomUserSeqEvent,
            ShareEvent,
        )

        try:
            from TikTokLive.events import SubNotifyEvent as SubscribeEvent
        except ImportError:
            try:
                from TikTokLive.events import SubscribeEvent  # versões antigas
            except ImportError:
                SubscribeEvent = None  # noqa: N806

        client = TikTokLiveClient(unique_id=f"@{self.username}")
        self._client = client
        ended = {"value": False}

        @client.on(CommentEvent)
        async def on_comment(e: Any) -> None:
            self.bus.publish({
                "kind": "chat",
                "platform": "tiktok",
                "id": getattr(getattr(e, "common", None), "msg_id", None) or f"tt{time.time_ns()}",
                "ts": time.time(),
                "user": {"name": _user_name(e.user) or "?", "color": None, "roles": _roles(e, self._host_id)},
                "fragments": [{"type": "text", "text": e.content or ""}],
            })

        @client.on(FollowEvent)
        async def on_follow(e: Any) -> None:
            self.bus.publish(activity("tiktok", "follow", _user_name(e.user), "seguiu"))

        @client.on(ShareEvent)
        async def on_share(e: Any) -> None:
            self.bus.publish(activity("tiktok", "share", _user_name(e.user), "compartilhou a live"))

        @client.on(GiftEvent)
        async def on_gift(e: Any) -> None:
            if e.streaking:
                return  # presente em sequência: espera terminar pra mostrar o total
            gift = e.gift
            name = getattr(gift, "name", "") or "presente"
            count = max(1, int(e.repeat_count or 1))
            coins = int(getattr(gift, "diamond_count", 0) or 0) * count
            text = f"mandou {name}" + (f" x{count}" if count > 1 else "") + (f" · {coins} moedas" if coins else "")
            self.bus.publish(activity("tiktok", "gift", _user_name(e.user), text))

        if SubscribeEvent is not None:
            @client.on(SubscribeEvent)
            async def on_sub(e: Any) -> None:
                self.bus.publish(activity("tiktok", "sub", _user_name(getattr(e, "user", None)), "virou assinante"))

        @client.on(LikeEvent)
        async def on_like(e: Any) -> None:
            if e.total:
                self.likes = max(self.likes, int(e.total))

        @client.on(RoomUserSeqEvent)
        async def on_viewers(e: Any) -> None:
            self.viewers = int(e.total or 0)

        @client.on(LiveEndEvent)
        async def on_end(_: Any) -> None:
            ended["value"] = True
            self._set_live(False)
            asyncio.create_task(client.disconnect())

        task = await client.start(fetch_live_check=True)

        # Conectou: pega título e horário de início (se falhar, segue sem)
        self._reset_live()
        self.started_at = time.time()
        try:
            room = await client.web.fetch_room_info()
            data = room.get("data", room) if isinstance(room, dict) else {}
            self.title = data.get("title") or ""
            self.started_at = float(data.get("create_time") or self.started_at)
            self.viewers = int(data.get("user_count") or 0)
            owner = data.get("owner") or {}
            self._host_id = int(owner.get("id") or 0) or None
        except Exception:  # noqa: BLE001
            pass

        self._set_live(True)
        self.bus.set_connection("tiktok", status="ok", detail="conectado ao chat")
        await task
        return ended["value"]
