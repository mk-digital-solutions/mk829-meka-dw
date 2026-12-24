"""Cabeçalhos de segurança, limite de corpo e limites de taxa em memória (um processo, um dicionário basta)."""
from __future__ import annotations

import threading
import time
from collections import deque

import config

CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
       f"form-action 'self' {' '.join(sorted({u.split('/auth/')[0] for u in config.OAUTH_CLIENT_REDIRECT_URIS}))}; "
       "frame-ancestors 'none'; base-uri 'none'")
CABECALHOS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cache-control", b"no-store"),
]
LIMITE_CORPO = {"/mcp": 256 * 1024, "/oauth/token": 16 * 1024, "/oauth/register": 16 * 1024, "/oauth/authorize": 16 * 1024}


class Janela:
    """No máximo `limite` batidas por chave nos últimos `janela_s` segundos."""

    def __init__(self, limite: int, janela_s: int):
        self.limite, self.janela_s = limite, janela_s
        self._b: dict[str, deque] = {}
        self._lock = threading.Lock()

    def bater(self, chave: str) -> bool:
        agora = time.time()
        with self._lock:
            q = self._b.setdefault(chave, deque())
            while q and q[0] <= agora - self.janela_s:
                q.popleft()
            if len(q) >= self.limite:
                return False
            q.append(agora)
            if len(self._b) > 10_000:
                for k in [k for k, v in self._b.items() if not v or v[-1] <= agora - self.janela_s]:
                    del self._b[k]
            return True

    def zerar(self):
        with self._lock:
            self._b.clear()


REGISTROS = Janela(10, 3600)     # registros dinâmicos por IP
CHAMADAS = Janela(120, 60)       # chamadas MCP por pessoa
ESCRITAS = Janela(30, 600)       # escritas MCP por pessoa
SQL = Janela(20, 60)             # banco_consultar_sql por pessoa


def ip(request) -> str:
    """O nginx da borda grava X-Real-IP a partir do PROXY protocol; sem ele, o par do socket."""
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "?")


class Guarda:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limite = LIMITE_CORPO.get(scope.get("path", ""))
        if limite:
            for k, v in scope.get("headers", []):
                if k == b"content-length" and v.isdigit() and int(v) > limite:
                    await send({"type": "http.response.start", "status": 413,
                                "headers": [(b"content-type", b"application/json")] + CABECALHOS})
                    await send({"type": "http.response.body", "body": b'{"error":"corpo grande demais"}'})
                    return
            lido = 0

            async def receber():
                nonlocal lido
                m = await receive()
                if m["type"] == "http.request":
                    lido += len(m.get("body", b""))
                    if lido > limite:
                        raise ValueError("corpo grande demais")
                return m
        else:
            receber = receive

        async def enviar(m):
            if m["type"] == "http.response.start":
                proprios = {k for k, _ in CABECALHOS}
                m["headers"] = [h for h in m.get("headers", []) if h[0].lower() not in proprios] + CABECALHOS
            await send(m)

        await self.app(scope, receber, enviar)
