"""StreamHub: painel único para Twitch + Kick + TikTok, feito pra rodar como dock do OBS.

Rodar:  python -m app.main     (ou start.ps1)
Abrir:  http://localhost:8787
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .bus import EventBus
from .events import kick_event, verify_kick_signature
from .missed_follows import MissedFollows
from .platforms import Kick, NotConnected, Platform, PlatformError, Twitch
from .store import TokenStore
from .tiktok_live import TikTokLive
from .tunnel import Tunnel
from .twitch_events import TwitchEventSub

store = TokenStore(config.TOKENS_FILE)
bus = EventBus()

twitch = Twitch(config.TWITCH_CLIENT_ID, config.TWITCH_CLIENT_SECRET, f"{config.BASE_URL}/auth/twitch/callback", store)
kick = Kick(config.KICK_CLIENT_ID, config.KICK_CLIENT_SECRET, f"{config.BASE_URL}/auth/kick/callback", store)
PLATFORMS: dict[str, Platform] = {"twitch": twitch, "kick": kick}

state = TokenStore(config.STATE_FILE)
eventsub = TwitchEventSub(twitch, bus)
missed_follows = MissedFollows(
    twitch, bus, state, config.FOLLOW_BACKFILL_DAYS, is_listening=lambda: eventsub.listening_to("channel.follow")
)
eventsub.on_ready = missed_follows.catch_up
eventsub.on_lost = missed_follows.connection_lost
tiktok = TikTokLive(bus, config.TIKTOK_USERNAME, config.TIKTOK_SIGN_API_KEY)
tunnel = Tunnel(bus, config.TUNNEL_MODE, config.PORT, config.CLOUDFLARED_PATH, config.TUNNEL_NAME, config.PUBLIC_URL)

# state -> (plataforma, dados extras como o PKCE verifier, criado_em)
_pending_logins: dict[str, tuple[str, dict[str, Any], float]] = {}


async def setup_kick_events() -> None:
    if not kick.is_connected():
        bus.set_connection("kick_webhook", status="off", detail="Kick não conectada")
        return
    try:
        result = await kick.ensure_event_subscriptions()
        failed = result["failed"]
        if not result["subscribed"]:
            first = next(iter(failed.items()))
            bus.set_connection("kick_webhook", status="error", detail=f"a Kick recusou as inscrições ({first[0]}: {first[1]})")
            return
        detail = "esperando o primeiro evento"
        if failed:
            detail += " · a Kick recusou: " + "; ".join(f"{k} ({v})" for k, v in failed.items())
        bus.set_connection("kick_webhook", status="waiting", detail=detail)
    except Exception as exc:  # noqa: BLE001
        bus.set_connection("kick_webhook", status="error", detail=f"não consegui inscrever eventos: {_error_message(exc)}")


@asynccontextmanager
async def lifespan(_: FastAPI):
    bus.bind_loop(asyncio.get_running_loop())
    tunnel.start()
    missed_follows.start()
    eventsub.restart()
    asyncio.create_task(setup_kick_events())
    tiktok.start()
    yield
    tunnel.stop()
    await tiktok.stop()
    await missed_follows.stop()  # antes do EventSub, pra salvar "ouvi até agora"
    await eventsub.stop()
    for p in PLATFORMS.values():
        await p.close()


class LocalOnly:
    """O túnel expõe a porta na internet: lá fora, só o webhook da Kick responde.
    O painel e a API só funcionam acessando por localhost."""

    LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            host = headers.get("host", "")
            host = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            external = "cf-ray" in headers or "cf-connecting-ip" in headers or host not in self.LOCAL_HOSTS
            if external and not scope.get("path", "").startswith("/webhooks/"):
                if scope["type"] == "http":
                    await send({"type": "http.response.start", "status": 404, "headers": [(b"content-type", b"text/plain")]})
                    await send({"type": "http.response.body", "body": b"not found"})
                else:
                    await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


app = FastAPI(title="StreamHub", lifespan=lifespan)
app.add_middleware(LocalOnly)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


def _get_platform(name: str) -> Platform:
    platform = PLATFORMS.get(name)
    if not platform:
        raise HTTPException(404, f"Plataforma desconhecida: {name}")
    return platform


def _error_message(exc: Exception) -> str:
    if isinstance(exc, PlatformError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _on_account_change(name: str) -> None:
    if name == "twitch":
        eventsub.restart()
    else:
        asyncio.create_task(setup_kick_events())


# ---------------- páginas ----------------
@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html")


# ---------------- login ----------------
@app.get("/auth/{name}/login", include_in_schema=False)
async def login(name: str):
    platform = _get_platform(name)
    if not platform.is_configured():
        return HTMLResponse(
            f"<h3>{platform.label} não configurada.</h3>"
            f"<p>Preencha {name.upper()}_CLIENT_ID e {name.upper()}_CLIENT_SECRET no arquivo .env "
            "e reinicie o StreamHub.</p>",
            status_code=400,
        )
    now = time.time()
    for key in [k for k, (_, _, t) in _pending_logins.items() if now - t > 600]:
        _pending_logins.pop(key, None)

    state = secrets.token_urlsafe(24)
    url, extra = platform.build_auth_url(state)
    _pending_logins[state] = (name, extra, now)
    return RedirectResponse(url)


@app.get("/auth/{name}/callback", include_in_schema=False)
async def callback(name: str, code: str | None = None, state: str | None = None, error: str | None = None):
    platform = _get_platform(name)
    if error:
        return RedirectResponse(f"/?error={name}:{error}")
    pending = _pending_logins.pop(state or "", None)
    if not code or not pending or pending[0] != name:
        return RedirectResponse(f"/?error={name}:login_invalido")
    try:
        await platform.exchange_code(code, pending[1])
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(f"<h3>Erro ao conectar {platform.label}</h3><pre>{_error_message(exc)}</pre>", 400)
    _on_account_change(name)
    return RedirectResponse(f"/?connected={name}")


@app.post("/auth/{name}/logout")
async def logout(name: str):
    _get_platform(name).logout()
    _on_account_change(name)
    return {"ok": True}


# ---------------- API: informações da live ----------------
@app.get("/api/status")
async def status():
    return {"platforms": [p.status() for p in PLATFORMS.values()] + [tiktok.status()]}


async def _safe_info(platform: Platform) -> dict[str, Any]:
    base = platform.status()
    if not platform.is_connected():
        return {**base, "info": None, "error": None}
    try:
        return {**base, "info": await platform.get_info(), "error": None}
    except NotConnected as exc:
        return {**platform.status(), "info": None, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {**base, "info": None, "error": _error_message(exc)}


@app.get("/api/info")
async def info():
    results = await asyncio.gather(*(_safe_info(p) for p in PLATFORMS.values()))
    # TikTok entra só nos números/chat: título e jogo não dá pra mudar por fora
    return {"platforms": [*results, tiktok.info()], "server_time": time.time()}


@app.get("/api/categories")
async def categories(platform: str = Query(...), q: str = Query(..., min_length=1)):
    p = _get_platform(platform)
    try:
        return {"results": await p.search_categories(q)}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"results": [], "error": _error_message(exc)}, status_code=200)


class PlatformUpdate(BaseModel):
    title: str | None = None
    category_id: str | None = None


class UpdateRequest(BaseModel):
    targets: dict[str, PlatformUpdate]


@app.post("/api/update")
async def update(req: UpdateRequest):
    async def run(name: str, upd: PlatformUpdate) -> tuple[str, dict[str, Any]]:
        p = _get_platform(name)
        title = upd.title.strip() if upd.title is not None else None
        if title == "":
            return name, {"ok": False, "error": "O título não pode ficar vazio."}
        try:
            await p.update(title, upd.category_id)
            return name, {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return name, {"ok": False, "error": _error_message(exc)}

    results = await asyncio.gather(*(run(n, u) for n, u in req.targets.items()))
    return {"results": dict(results)}


# ---------------- API: chat ----------------
class ChatSend(BaseModel):
    message: str
    targets: list[str]


@app.post("/api/chat/send")
async def chat_send(req: ChatSend):
    message = req.message.strip()
    if not message:
        return {"results": {}, "error": "Mensagem vazia."}
    if len(message) > 500:
        return {"results": {}, "error": "Máximo de 500 caracteres."}

    async def run(name: str) -> tuple[str, dict[str, Any]]:
        p = _get_platform(name)
        if not p.is_connected():
            return name, {"ok": False, "error": "não conectada"}
        try:
            await p.send_chat(message)
            return name, {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return name, {"ok": False, "error": _error_message(exc)}

    results = await asyncio.gather(*(run(n) for n in req.targets if n in PLATFORMS))
    return {"results": dict(results)}


@app.post("/api/kick/resubscribe")
async def kick_resubscribe():
    await setup_kick_events()
    return {"ok": True, "state": bus.connections.get("kick_webhook")}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    queue = bus.subscribe()
    try:
        await ws.send_json(bus.snapshot())
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), 25)
            except asyncio.TimeoutError:
                event = {"kind": "ping"}
            await ws.send_json(event)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(queue)


# ---------------- webhook da Kick (única rota acessível pelo túnel) ----------------
_seen_kick_ids: deque[str] = deque(maxlen=1000)
_kick_key: dict[str, str] = {}


async def _kick_signature_ok(message_id: str, timestamp: str, body: bytes, signature: str) -> bool:
    if not signature:
        return False
    for attempt in range(2):
        if "pem" not in _kick_key or attempt == 1:
            try:
                _kick_key["pem"] = await kick.public_key()
            except Exception:  # noqa: BLE001
                return False
        if verify_kick_signature(_kick_key["pem"], message_id, timestamp, body, signature):
            return True
    return False


@app.post("/webhooks/kick", include_in_schema=False)
async def kick_webhook(request: Request):
    body = await request.body()
    h = request.headers
    message_id = h.get("kick-event-message-id", "")
    event_type = h.get("kick-event-type", "")

    if config.KICK_VERIFY_SIGNATURE:
        ok = await _kick_signature_ok(message_id, h.get("kick-event-message-timestamp", ""), body, h.get("kick-event-signature", ""))
        if not ok:
            bus.set_connection("kick_webhook", status="error", detail="chegou um evento com assinatura inválida (ignorado)")
            return JSONResponse({"error": "invalid signature"}, status_code=400)

    if message_id and message_id in _seen_kick_ids:
        return {"ok": True}
    if message_id:
        _seen_kick_ids.append(message_id)

    state = bus.connections.get("kick_webhook", {})
    if state.get("status") != "ok" or time.time() - float(state.get("last_event") or 0) > 30:
        bus.set_connection("kick_webhook", status="ok", detail="recebendo eventos", last_event=time.time())

    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        return {"ok": True}
    event = kick_event(event_type, payload)
    if event:
        bus.publish(event)
    return {"ok": True}


def run() -> None:
    import uvicorn

    print(f"\n  StreamHub rodando em {config.BASE_URL}\n")
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="warning")


if __name__ == "__main__":
    run()
