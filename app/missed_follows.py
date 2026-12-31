"""Follows da Twitch que chegaram com o StreamHub fechado (ou sem internet).

O EventSub só entrega o que acontece enquanto o hub está conectado e não reenvia
nada depois. Então:
  - enquanto o EventSub está conectado (e com follows inscritos), salva de tempos em
    tempos "até quando eu estava ouvindo" no state.json;
  - toda vez que o EventSub conecta (ao abrir o hub, ou depois de cair a internet),
    pergunta pra Twitch quem seguiu desde então e coloca no feed marcado como "offline".

A Kick não tem endpoint público que liste seguidores, então isso é só pra Twitch.
"""

from __future__ import annotations

import asyncio
import time
from typing import Callable

from .bus import EventBus
from .events import activity
from .platforms.twitch import Twitch
from .store import TokenStore

STATE_KEY = "twitch_follows"
HEARTBEAT_SECONDS = 30
MAX_ITEMS = 50  # não deixa uma enxurrada de follows antigos empurrar o resto do feed


class MissedFollows:
    def __init__(
        self,
        twitch: Twitch,
        bus: EventBus,
        state: TokenStore,
        first_run_days: int,
        is_listening: Callable[[], bool],
    ):
        self.twitch = twitch
        self.bus = bus
        self.state = state
        self.first_run_days = first_run_days
        self.is_listening = is_listening  # EventSub conectado E com channel.follow ativo
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._caught_up = False  # só avança o "até quando" depois de buscar o que perdeu

    # ---------- "até quando eu estava ouvindo" ----------
    def _listened_until(self) -> float | None:
        value = (self.state.get(STATE_KEY) or {}).get("listened_until")
        return float(value) if value else None

    def _save_listened_until(self, ts: float) -> None:
        self.state.update(STATE_KEY, listened_until=ts)

    def connection_lost(self) -> None:
        """O EventSub caiu: daqui pra frente, o que chegar só vem pela busca."""
        self._caught_up = False

    def start(self) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._heartbeat())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self._caught_up and self.is_listening():
            self._save_listened_until(time.time())

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            if self._caught_up and self.is_listening():
                self._save_listened_until(time.time())

    # ---------- busca ----------
    async def catch_up(self) -> None:
        """Chamado logo depois que o EventSub conecta e inscreve os eventos."""
        async with self._lock:
            until = time.time()
            since = self._listened_until()
            if since is None:
                if self.first_run_days <= 0:
                    self._save_listened_until(until)
                    self._caught_up = True
                    return
                since = until - self.first_run_days * 86400

            try:
                follows = await self.twitch.followers_between(since, until)
            except Exception as exc:  # noqa: BLE001
                # Não avança o "até quando": na próxima conexão tenta de novo o mesmo período.
                print(f"  [follows perdidos] não consegui buscar: {exc}")
                return

            already = {
                a.get("user_id")
                for a in self.bus.activity
                if a.get("platform") == "twitch" and a.get("type") == "follow" and a.get("user_id")
            }
            fresh = [f for f in follows if f["user_id"] not in already][:MAX_ITEMS]
            for f in reversed(fresh):  # do mais antigo pro mais novo
                self.bus.publish(
                    activity("twitch", "follow", f["user_name"], "seguiu", ts=f["ts"], user_id=f["user_id"], missed=True)
                )

            self._save_listened_until(until)
            self._caught_up = True
            if fresh:
                print(f"  [follows perdidos] {len(fresh)} follow(s) da Twitch enquanto o hub estava fechado")
