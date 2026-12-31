"""Sobe o cloudflared junto com o StreamHub e descobre a URL pública."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from collections import deque
from pathlib import Path

from .bus import EventBus

QUICK_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

WINDOWS_CANDIDATES = [
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    str(Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe"),
]


def find_cloudflared(custom: str = "") -> str | None:
    if custom and Path(custom).exists():
        return custom
    found = shutil.which("cloudflared")
    if found:
        return found
    for candidate in WINDOWS_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


class Tunnel:
    def __init__(self, bus: EventBus, mode: str, port: int, binary: str, name: str, public_url: str):
        self.bus = bus
        self.mode = mode
        self.port = port
        self.binary = binary
        self.name = name
        self.public_url = public_url
        self.url: str | None = None
        self.proc: subprocess.Popen | None = None
        self._last_lines: deque[str] = deque(maxlen=5)

    def start(self) -> None:
        if self.mode == "off":
            if self.public_url:
                self.url = self.public_url
                self.bus.set_connection("tunnel", status="ok", url=self.url, detail="URL pública manual")
            else:
                self.bus.set_connection("tunnel", status="off", url=None, detail="túnel desligado (TUNNEL_MODE=off)")
            return

        exe = find_cloudflared(self.binary)
        if not exe:
            self.bus.set_connection(
                "tunnel", status="error", url=None,
                detail="cloudflared não encontrado. Instale com: winget install --id Cloudflare.cloudflared",
            )
            return

        local = f"http://localhost:{self.port}"
        if self.mode == "named":
            if not self.name or not self.public_url:
                self.bus.set_connection("tunnel", status="error", url=None, detail="Preencha TUNNEL_NAME e PUBLIC_URL no .env")
                return
            args = [exe, "tunnel", "--no-autoupdate", "run", "--url", local, self.name]
        else:
            args = [exe, "tunnel", "--no-autoupdate", "--url", local]

        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # type: ignore[attr-defined]
        try:
            self.proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", creationflags=flags,
            )
        except OSError as exc:
            self.bus.set_connection("tunnel", status="error", url=None, detail=f"não consegui abrir o cloudflared: {exc}")
            return

        self.bus.set_connection("tunnel", status="connecting", url=None, detail="abrindo túnel…")
        threading.Thread(target=self._read_output, daemon=True).start()

    def _read_output(self) -> None:
        assert self.proc and self.proc.stderr
        for line in self.proc.stderr:
            line = line.strip()
            if line:
                self._last_lines.append(line)
            if self.url:
                continue
            if self.mode == "quick":
                match = QUICK_URL.search(line)
                if match:
                    self.url = match.group(0)
                    self.bus.set_connection_threadsafe(
                        "tunnel", status="ok", url=self.url, detail="túnel rápido: a URL muda toda vez que o StreamHub reinicia"
                    )
            elif "Registered tunnel connection" in line:
                self.url = self.public_url
                self.bus.set_connection_threadsafe("tunnel", status="ok", url=self.url, detail="túnel fixo")
        last = self._last_lines[-1] if self._last_lines else ""
        self.url = None
        self.bus.set_connection_threadsafe("tunnel", status="error", url=None, detail=f"cloudflared fechou. {last[:160]}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
