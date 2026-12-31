"""Base comum: login OAuth, renovação de token e chamadas autenticadas.

Cada plataforma (Twitch, Kick...) herda daqui e implementa só o que é dela.
Todas devolvem os dados no MESMO formato, assim o painel não precisa saber
de onde veio cada coisa.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ..store import TokenStore


class PlatformError(Exception):
    pass


class NotConnected(PlatformError):
    pass


def normalize_time(value: str | None) -> str | None:
    """Converte os formatos de data das plataformas para ISO 8601 em UTC."""
    if not value:
        return None
    text = value.strip()
    if text.startswith("0001-01-01"):
        return None
    # Kick às vezes usa "2026-11-14 18:03:57" (UTC, sem fuso)
    if " " in text and "T" not in text:
        text = text.replace(" ", "T")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Platform:
    name: str = ""
    label: str = ""
    token_url: str = ""
    api_base: str = ""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str, store: TokenStore):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.store = store
        self.http = httpx.AsyncClient(timeout=15.0)

    # ---------- estado ----------
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def token(self) -> dict[str, Any] | None:
        return self.store.get(self.name)

    def is_connected(self) -> bool:
        tok = self.token()
        return bool(tok and tok.get("access_token"))

    def status(self) -> dict[str, Any]:
        tok = self.token() or {}
        return {
            "platform": self.name,
            "label": self.label,
            "configured": self.is_configured(),
            "connected": self.is_connected(),
            "user": tok.get("user"),
        }

    # ---------- OAuth ----------
    def build_auth_url(self, state: str) -> tuple[str, dict[str, Any]]:
        """Devolve (url, dados_extras_para_guardar_ate_o_callback)."""
        raise NotImplementedError

    def token_exchange_extra(self, extra: dict[str, Any]) -> dict[str, str]:
        return {}

    async def exchange_code(self, code: str, extra: dict[str, Any]) -> None:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.redirect_uri,
            **self.token_exchange_extra(extra),
        }
        resp = await self.http.post(self.token_url, data=data)
        if resp.status_code != 200:
            raise PlatformError(f"Falha ao trocar o código ({resp.status_code}): {resp.text[:300]}")
        self._save_token(resp.json())
        user = await self.fetch_user()
        self.store.update(self.name, user=user)

    def _save_token(self, payload: dict[str, Any]) -> None:
        current = self.token() or {}
        expires_in = int(payload.get("expires_in") or 3600)
        current.update(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token") or current.get("refresh_token"),
            expires_at=time.time() + expires_in - 60,
        )
        self.store.set(self.name, current)

    async def refresh(self) -> None:
        tok = self.token()
        if not tok or not tok.get("refresh_token"):
            raise NotConnected(f"{self.label} não está conectado")
        resp = await self.http.post(
            self.token_url,
            data={
                "grant_type": "refresh_token",
                "refresh_token": tok["refresh_token"],
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
        )
        if resp.status_code != 200:
            self.store.clear(self.name)
            raise NotConnected(f"Sessão da {self.label} expirou. Conecte de novo.")
        self._save_token(resp.json())

    def logout(self) -> None:
        self.store.clear(self.name)

    # ---------- chamadas ----------
    def auth_headers(self, access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        tok = self.token()
        if not tok or not tok.get("access_token"):
            raise NotConnected(f"{self.label} não está conectado")
        if time.time() >= float(tok.get("expires_at") or 0):
            await self.refresh()
            tok = self.token()

        url = path if path.startswith("http") else f"{self.api_base}{path}"
        resp = await self.http.request(method, url, headers=self.auth_headers(tok["access_token"]), **kwargs)
        if resp.status_code == 401:
            await self.refresh()
            tok = self.token()
            resp = await self.http.request(method, url, headers=self.auth_headers(tok["access_token"]), **kwargs)
        return resp

    # ---------- o que cada plataforma implementa ----------
    async def fetch_user(self) -> dict[str, Any]:
        raise NotImplementedError

    async def get_info(self) -> dict[str, Any]:
        """Formato comum:
        {
          "title": str, "category": {"id","name","image"} | None,
          "live": {"is_live": bool, "viewers": int, "started_at": iso | None}
        }
        """
        raise NotImplementedError

    async def search_categories(self, query: str) -> list[dict[str, Any]]:
        """Lista de {"id","name","image"}."""
        raise NotImplementedError

    async def update(self, title: str | None, category_id: str | None) -> None:
        raise NotImplementedError

    async def send_chat(self, message: str) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        await self.http.aclose()
