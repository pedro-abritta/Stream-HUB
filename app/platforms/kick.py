from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import urlencode

from .base import Platform, PlatformError, normalize_time

# Escopos já pensando nas próximas fases (chat e alertas).
SCOPES = [
    "user:read",
    "channel:read",
    "channel:write",     # trocar título e categoria
    "chat:write",        # responder no chat (fase 2)
    "events:subscribe",  # receber chat/follow/sub por webhook (fases 2 e 3)
]


KICK_EVENTS = [
    "chat.message.sent",
    "channel.followed",
    "channel.subscription.new",
    "channel.subscription.renewal",
    "channel.subscription.gifts",
    "livestream.status.updated",
    "kicks.gifted",
]


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _category(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw or not raw.get("id"):
        return None
    return {"id": str(raw["id"]), "name": raw.get("name"), "image": raw.get("thumbnail")}


class Kick(Platform):
    name = "kick"
    label = "Kick"
    token_url = "https://id.kick.com/oauth/token"
    api_base = "https://api.kick.com/public/v1"

    def build_auth_url(self, state: str) -> tuple[str, dict[str, Any]]:
        verifier, challenge = _pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"https://id.kick.com/oauth/authorize?{urlencode(params)}", {"code_verifier": verifier}

    def token_exchange_extra(self, extra: dict[str, Any]) -> dict[str, str]:
        return {"code_verifier": extra["code_verifier"]}

    async def fetch_user(self) -> dict[str, Any]:
        resp = await self.request("GET", "/users")
        resp.raise_for_status()
        u = resp.json()["data"][0]
        return {"id": str(u.get("user_id")), "name": u.get("name"), "avatar": u.get("profile_picture")}

    async def _my_channel(self) -> dict[str, Any]:
        # Sem parâmetros, /channels devolve o canal do usuário logado.
        resp = await self.request("GET", "/channels")
        resp.raise_for_status()
        data = resp.json().get("data") or []
        if not data:
            raise PlatformError("Não encontrei o seu canal na Kick.")
        return data[0]

    async def get_info(self) -> dict[str, Any]:
        channel = await self._my_channel()
        stream = channel.get("stream") or {}
        is_live = bool(stream.get("is_live"))
        live = {
            "is_live": is_live,
            "viewers": int(stream.get("viewer_count") or 0) if is_live else 0,
            "started_at": normalize_time(stream.get("start_time")) if is_live else None,
        }
        return {"title": channel.get("stream_title") or "", "category": _category(channel.get("category")), "live": live}

    async def search_categories(self, query: str) -> list[dict[str, Any]]:
        # A Kick tem duas versões desse endpoint. Tenta a v1 (busca por texto)
        # e, se não responder, cai para a v2 (filtro por nome).
        attempts = [
            (f"{self.api_base}/categories", {"q": query}),
            ("https://api.kick.com/public/v2/categories", {"name": query, "limit": 10}),
        ]
        last_error = ""
        for url, params in attempts:
            resp = await self.request("GET", url, params=params)
            if resp.status_code == 200:
                items = resp.json().get("data") or []
                return [c for c in (_category(i) for i in items[:10]) if c]
            last_error = f"{resp.status_code}: {resp.text[:200]}"
        raise PlatformError(f"Busca de categorias da Kick falhou ({last_error})")

    async def send_chat(self, message: str) -> None:
        user = (self.token() or {}).get("user") or {}
        if not user.get("id"):
            raise PlatformError("Usuário da Kick desconhecido. Conecte de novo.")
        resp = await self.request(
            "POST", "/chat", json={"broadcaster_user_id": int(user["id"]), "content": message, "type": "user"}
        )
        if resp.status_code not in (200, 201):
            raise PlatformError(f"Kick não enviou ({resp.status_code}): {resp.text[:200]}")

    async def ensure_event_subscriptions(self) -> dict[str, Any]:
        """Inscreve o app nos eventos (chegam por webhook na URL configurada no app da Kick)."""
        user = (self.token() or {}).get("user") or {}
        if not user.get("id"):
            raise PlatformError("Usuário da Kick desconhecido. Conecte de novo.")
        uid = int(user["id"])

        existing = await self._existing_subscriptions()
        missing = [e for e in KICK_EVENTS if e not in existing]
        errors: dict[str, str] = {}

        for event in missing:
            # Um por vez: se a Kick recusar um evento, os outros não são afetados
            body = {"broadcaster_user_id": uid, "events": [{"name": event, "version": 1}], "method": "webhook"}
            resp = await self.request("POST", "/events/subscriptions", json=body)
            if resp.status_code not in (200, 201):
                errors[event] = f"{resp.status_code}: {resp.text[:120]}"
                continue
            # A Kick responde 200 mesmo quando recusa: o erro vem dentro de cada item
            for item in resp.json().get("data") or []:
                if item.get("error"):
                    errors[event] = str(item["error"])[:120]

        # Confere o que de fato ficou inscrito
        existing = await self._existing_subscriptions()
        failed = {e: errors.get(e, "não apareceu na lista da Kick") for e in KICK_EVENTS if e not in existing}
        return {"subscribed": [e for e in KICK_EVENTS if e in existing], "failed": failed}

    async def _existing_subscriptions(self) -> set[str]:
        resp = await self.request("GET", "/events/subscriptions")
        if resp.status_code != 200:
            raise PlatformError(f"não consegui listar inscrições ({resp.status_code}): {resp.text[:150]}")
        return {s.get("event") or s.get("name") for s in resp.json().get("data") or []}

    async def public_key(self) -> str:
        resp = await self.http.get(f"{self.api_base}/public-key")
        if resp.status_code != 200:
            resp = await self.request("GET", "/public-key")
        resp.raise_for_status()
        return resp.json()["data"]["public_key"]

    async def update(self, title: str | None, category_id: str | None) -> None:
        body: dict[str, Any] = {}
        if title is not None:
            body["stream_title"] = title
        if category_id:
            body["category_id"] = int(category_id)
        if not body:
            return
        resp = await self.request("PATCH", "/channels", json=body)
        if resp.status_code not in (200, 204):
            raise PlatformError(f"Kick recusou a atualização ({resp.status_code}): {resp.text[:300]}")
