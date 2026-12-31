"""Converte mensagens e eventos de cada plataforma para um formato único.

Chat:
  {"kind": "chat", "platform", "id", "ts", "user": {"name", "color", "roles": [...]},
   "fragments": [{"type": "text", "text"} | {"type": "emote", "name", "url"}]}

Atividade:
  {"kind": "activity", "platform", "id", "ts", "type", "user", "text", "message"}
  type: follow | sub | resub | gift | cheer | raid | kicks

Status da live:
  {"kind": "status", "platform", "live": bool}
"""

from __future__ import annotations

import base64
import re
import time
import uuid
from typing import Any

TWITCH_EMOTE_URL = "https://static-cdn.jtvnw.net/emoticons/v2/{id}/default/dark/1.0"
KICK_EMOTE_URL = "https://files.kick.com/emotes/{id}/fullsize"
KICK_EMOTE_TOKEN = re.compile(r"\[emote:(\d+):([^\]]*)\]")

ROLE_MAP = {
    "broadcaster": "streamer",
    "moderator": "mod",
    "vip": "vip",
    "subscriber": "sub",
    "founder": "sub",
    "og": "og",
    "verified": "verificado",
    "staff": "staff",
}


def _now() -> float:
    return time.time()


def _new_id() -> str:
    return uuid.uuid4().hex


def _roles(types: list[str]) -> list[str]:
    seen: list[str] = []
    for t in types:
        role = ROLE_MAP.get((t or "").lower())
        if role and role not in seen:
            seen.append(role)
    return seen


def activity(
    platform: str,
    type_: str,
    user: str | None,
    text: str,
    message: str | None = None,
    *,
    ts: float | None = None,
    user_id: str | None = None,
    missed: bool = False,
) -> dict[str, Any]:
    """`missed=True`: aconteceu com o StreamHub fechado e foi buscado depois."""
    return {
        "kind": "activity",
        "platform": platform,
        "id": _new_id(),
        "ts": ts if ts is not None else _now(),
        "type": type_,
        "user": user or "Anônimo",
        "user_id": user_id,
        "text": text,
        "message": message or None,
        "missed": missed,
    }


# ---------------------------------------------------------------- Twitch
def twitch_chat(event: dict[str, Any]) -> dict[str, Any]:
    fragments = []
    for frag in (event.get("message") or {}).get("fragments") or []:
        if frag.get("type") == "emote" and frag.get("emote", {}).get("id"):
            fragments.append({"type": "emote", "name": frag.get("text", ""), "url": TWITCH_EMOTE_URL.format(id=frag["emote"]["id"])})
        else:
            fragments.append({"type": "text", "text": frag.get("text", "")})
    if not fragments:
        fragments = [{"type": "text", "text": (event.get("message") or {}).get("text", "")}]
    return {
        "kind": "chat",
        "platform": "twitch",
        "id": event.get("message_id") or _new_id(),
        "ts": _now(),
        "user": {
            "name": event.get("chatter_user_name") or event.get("chatter_user_login") or "?",
            "color": event.get("color") or None,
            "roles": _roles([b.get("set_id", "") for b in event.get("badges") or []]),
        },
        "fragments": fragments,
    }


def twitch_event(sub_type: str, e: dict[str, Any]) -> dict[str, Any] | None:
    tier = lambda: str(int(e.get("tier", "1000")) // 1000)  # noqa: E731
    if sub_type == "channel.chat.message":
        return twitch_chat(e)
    if sub_type == "channel.follow":
        return activity("twitch", "follow", e.get("user_name"), "seguiu", user_id=e.get("user_id"))
    if sub_type == "channel.subscribe":
        if e.get("is_gift"):
            return None  # já aparece no evento de gift
        return activity("twitch", "sub", e.get("user_name"), f"sub tier {tier()}")
    if sub_type == "channel.subscription.message":
        months = e.get("cumulative_months") or 0
        return activity("twitch", "resub", e.get("user_name"), f"resub · {months} meses", (e.get("message") or {}).get("text"))
    if sub_type == "channel.subscription.gift":
        total = e.get("total") or 1
        name = None if e.get("is_anonymous") else e.get("user_name")
        return activity("twitch", "gift", name, f"deu {total} sub{'s' if total != 1 else ''} tier {tier()}")
    if sub_type == "channel.cheer":
        name = None if e.get("is_anonymous") else e.get("user_name")
        return activity("twitch", "cheer", name, f"{e.get('bits', 0)} bits", e.get("message"))
    if sub_type == "channel.raid":
        return activity("twitch", "raid", e.get("from_broadcaster_user_name"), f"raid com {e.get('viewers', 0)}")
    if sub_type == "stream.online":
        return {"kind": "status", "platform": "twitch", "live": True}
    if sub_type == "stream.offline":
        return {"kind": "status", "platform": "twitch", "live": False}
    return None


# ---------------------------------------------------------------- Kick
def kick_fragments(content: str) -> list[dict[str, Any]]:
    fragments: list[dict[str, Any]] = []
    pos = 0
    for m in KICK_EMOTE_TOKEN.finditer(content or ""):
        if m.start() > pos:
            fragments.append({"type": "text", "text": content[pos:m.start()]})
        fragments.append({"type": "emote", "name": m.group(2), "url": KICK_EMOTE_URL.format(id=m.group(1))})
        pos = m.end()
    if pos < len(content or ""):
        fragments.append({"type": "text", "text": content[pos:]})
    return fragments or [{"type": "text", "text": ""}]


def kick_chat(p: dict[str, Any]) -> dict[str, Any]:
    sender = p.get("sender") or {}
    identity = sender.get("identity") or {}
    badges = identity.get("badges") or []
    return {
        "kind": "chat",
        "platform": "kick",
        "id": p.get("message_id") or _new_id(),
        "ts": _now(),
        "user": {
            "name": sender.get("username") or "?",
            "color": identity.get("username_color") or identity.get("color") or None,
            "roles": _roles([b.get("type", "") for b in badges]),
        },
        "fragments": kick_fragments(p.get("content") or ""),
    }


def _kick_user(obj: dict[str, Any] | None) -> str | None:
    if not obj or obj.get("is_anonymous"):
        return None
    return obj.get("username")


def kick_event(event_type: str, p: dict[str, Any]) -> dict[str, Any] | None:
    if event_type == "chat.message.sent":
        return kick_chat(p)
    if event_type == "channel.followed":
        return activity("kick", "follow", _kick_user(p.get("follower")), "seguiu")
    if event_type == "channel.subscription.new":
        return activity("kick", "sub", _kick_user(p.get("subscriber")), "se inscreveu")
    if event_type == "channel.subscription.renewal":
        months = p.get("duration") or 0
        return activity("kick", "resub", _kick_user(p.get("subscriber")), f"resub · {months} meses")
    if event_type == "channel.subscription.gifts":
        total = len(p.get("giftees") or []) or 1
        return activity("kick", "gift", _kick_user(p.get("gifter")), f"deu {total} sub{'s' if total != 1 else ''}")
    if event_type == "kicks.gifted":
        gift = p.get("gift") or {}
        return activity("kick", "kicks", _kick_user(p.get("sender")), f"{gift.get('amount', 0)} KICKs", gift.get("message"))
    if event_type == "livestream.status.updated":
        return {"kind": "status", "platform": "kick", "live": bool(p.get("is_live"))}
    return None


def verify_kick_signature(public_key_pem: str, message_id: str, timestamp: str, body: bytes, signature_b64: str) -> bool:
    """Kick assina `{message_id}.{timestamp}.{body}` com RSA PKCS1v15 + SHA-256."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    try:
        key = serialization.load_pem_public_key(public_key_pem.encode())
        signed = f"{message_id}.{timestamp}.".encode() + body
        key.verify(base64.b64decode(signature_b64), signed, padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
