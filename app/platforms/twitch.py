from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from .base import Platform, PlatformError, normalize_time

# Escopos já pensando nas próximas fases (chat e alertas),
# assim você não precisa reconectar depois.
SCOPES = [
    "channel:manage:broadcast",   # trocar título e jogo
    "user:read:chat",             # ler chat (fase 2)
    "user:write:chat",            # responder no chat (fase 2)
    "moderator:read:followers",   # alertas de follow (fase 3)
    "channel:read:subscriptions", # alertas de sub (fase 3)
    "bits:read",                  # alertas de bits (fase 3)
]


def _box_art(url: str | None, w: int = 52, h: int = 72) -> str | None:
    if not url:
        return None
    return url.replace("{width}", str(w)).replace("{height}", str(h))


class Twitch(Platform):
    name = "twitch"
    label = "Twitch"
    token_url = "https://id.twitch.tv/oauth2/token"
    api_base = "https://api.twitch.tv/helix"

    def build_auth_url(self, state: str) -> tuple[str, dict[str, Any]]:
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
            "force_verify": "true",
        }
        return f"https://id.twitch.tv/oauth2/authorize?{urlencode(params)}", {}

    def auth_headers(self, access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}", "Client-Id": self.client_id}

    def _broadcaster_id(self) -> str:
        user = (self.token() or {}).get("user") or {}
        if not user.get("id"):
            raise PlatformError("Usuário da Twitch desconhecido. Conecte de novo.")
        return user["id"]

    async def fetch_user(self) -> dict[str, Any]:
        resp = await self.request("GET", "/users")
        resp.raise_for_status()
        u = resp.json()["data"][0]
        return {"id": u["id"], "login": u["login"], "name": u["display_name"], "avatar": u.get("profile_image_url")}

    async def get_info(self) -> dict[str, Any]:
        bid = self._broadcaster_id()

        ch = await self.request("GET", "/channels", params={"broadcaster_id": bid})
        ch.raise_for_status()
        channel = ch.json()["data"][0]

        st = await self.request("GET", "/streams", params={"user_id": bid})
        st.raise_for_status()
        streams = st.json()["data"]

        category = None
        if channel.get("game_id"):
            image = None
            g = await self.request("GET", "/games", params={"id": channel["game_id"]})
            if g.status_code == 200 and g.json().get("data"):
                image = _box_art(g.json()["data"][0].get("box_art_url"))
            category = {"id": channel["game_id"], "name": channel.get("game_name"), "image": image}

        live = {"is_live": False, "viewers": 0, "started_at": None}
        if streams:
            s = streams[0]
            live = {"is_live": True, "viewers": int(s.get("viewer_count") or 0), "started_at": normalize_time(s.get("started_at"))}

        return {"title": channel.get("title") or "", "category": category, "live": live}

    async def search_categories(self, query: str) -> list[dict[str, Any]]:
        resp = await self.request("GET", "/search/categories", params={"query": query, "first": 10})
        resp.raise_for_status()
        return [
            {"id": c["id"], "name": c["name"], "image": _box_art(c.get("box_art_url"))}
            for c in resp.json().get("data", [])
        ]

    async def send_chat(self, message: str) -> None:
        bid = self._broadcaster_id()
        resp = await self.request("POST", "/chat/messages", json={"broadcaster_id": bid, "sender_id": bid, "message": message})
        if resp.status_code != 200:
            raise PlatformError(f"Twitch não enviou ({resp.status_code}): {resp.text[:200]}")
        data = (resp.json().get("data") or [{}])[0]
        if not data.get("is_sent", True):
            reason = (data.get("drop_reason") or {}).get("message") or "mensagem bloqueada"
            raise PlatformError(f"Twitch bloqueou: {reason}")

    async def followers_between(self, since: float, until: float, max_pages: int = 5) -> list[dict[str, Any]]:
        """Follows com `since < followed_at <= until` (timestamps Unix), do mais novo pro mais antigo.

        A Twitch devolve a lista já ordenada do mais recente pro mais antigo,
        então dá pra parar de paginar assim que passar do `since`.
        Precisa do escopo moderator:read:followers.
        """
        bid = self._broadcaster_id()
        params: dict[str, Any] = {"broadcaster_id": bid, "first": 100}
        found: list[dict[str, Any]] = []
        for _ in range(max_pages):
            resp = await self.request("GET", "/channels/followers", params=params)
            if resp.status_code != 200:
                raise PlatformError(f"Twitch não listou os seguidores ({resp.status_code}): {resp.text[:200]}")
            body = resp.json()
            reached_end = False
            for f in body.get("data") or []:
                iso = normalize_time(f.get("followed_at"))
                if not iso:
                    continue
                ts = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
                if ts <= since:
                    reached_end = True
                    break
                if ts <= until:
                    found.append({
                        "user_id": f.get("user_id"),
                        "user_name": f.get("user_name") or f.get("user_login"),
                        "ts": ts,
                    })
            cursor = (body.get("pagination") or {}).get("cursor")
            if reached_end or not cursor:
                break
            params["after"] = cursor
        return found

    async def update(self, title: str | None, category_id: str | None) -> None:
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if category_id:
            body["game_id"] = str(category_id)
        if not body:
            return
        resp = await self.request("PATCH", "/channels", params={"broadcaster_id": self._broadcaster_id()}, json=body)
        if resp.status_code not in (200, 204):
            raise PlatformError(f"Twitch recusou a atualização ({resp.status_code}): {resp.text[:300]}")
