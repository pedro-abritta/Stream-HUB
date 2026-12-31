import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

PORT = int(os.getenv("PORT", "8787"))
BASE_URL = f"http://localhost:{PORT}"

TWITCH_CLIENT_ID = os.getenv("TWITCH_CLIENT_ID", "").strip()
TWITCH_CLIENT_SECRET = os.getenv("TWITCH_CLIENT_SECRET", "").strip()

KICK_CLIENT_ID = os.getenv("KICK_CLIENT_ID", "").strip()
KICK_CLIENT_SECRET = os.getenv("KICK_CLIENT_SECRET", "").strip()

# TikTok: só leitura (chat, presentes, follows, espectadores), sem login. Basta o @ do canal.
TIKTOK_USERNAME = os.getenv("TIKTOK_USERNAME", "").strip().lstrip("@")
# Opcional: chave do Euler Stream (servidor de assinatura que a biblioteca usa) pra ter limite maior
TIKTOK_SIGN_API_KEY = os.getenv("TIKTOK_SIGN_API_KEY", "").strip()

# Túnel Cloudflare (pra Kick conseguir mandar os webhooks até o seu PC)
#   quick = túnel rápido grátis, sem conta (a URL muda a cada reinício)
#   named = túnel fixo com domínio seu na Cloudflare (preencha TUNNEL_NAME e PUBLIC_URL)
#   off   = sem túnel (use PUBLIC_URL se você expõe a porta de outro jeito)
TUNNEL_MODE = os.getenv("TUNNEL_MODE", "quick").strip().lower()
TUNNEL_NAME = os.getenv("TUNNEL_NAME", "").strip()
PUBLIC_URL = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
CLOUDFLARED_PATH = os.getenv("CLOUDFLARED_PATH", "").strip()
KICK_VERIFY_SIGNATURE = os.getenv("KICK_VERIFY_SIGNATURE", "true").strip().lower() not in ("0", "false", "no")

# Follows da Twitch que chegaram com o StreamHub fechado: na primeira vez que rodar,
# busca os dos últimos N dias. Depois, busca desde a última vez que o hub esteve aberto.
FOLLOW_BACKFILL_DAYS = max(0, int(os.getenv("FOLLOW_BACKFILL_DAYS", "7") or 0))

TOKENS_FILE = BASE_DIR / "tokens.json"
STATE_FILE = BASE_DIR / "state.json"
STATIC_DIR = Path(__file__).resolve().parent / "static"
