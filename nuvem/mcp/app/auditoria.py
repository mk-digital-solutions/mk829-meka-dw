"""Trilha de auditoria do MCP (governanca.auditoria, só inclusão): quem, ferramenta, argumentos sem segredo, desfecho."""
from __future__ import annotations

import json
import logging

import banco

log = logging.getLogger("mcp.auditoria")
_SEGREDO = ("senha", "password", "token", "secret", "segredo", "chave", "credencial")


def _limpar(v, profundidade=0):
    if profundidade > 4:
        return "…"
    if isinstance(v, dict):
        return {k: ("***" if any(s in str(k).lower() for s in _SEGREDO) else _limpar(x, profundidade + 1)) for k, x in v.items()}
    if isinstance(v, list):
        return [_limpar(x, profundidade + 1) for x in v[:50]]
    if isinstance(v, str) and len(v) > 2000:
        return v[:2000] + "…"
    return v


def registrar(email: str, ferramenta: str, argumentos: dict | None, desfecho: str, detalhe: str = "",
              duracao_ms: int | None = None) -> None:
    """Nunca derruba a chamada; a falha de auditoria vai ao log como erro (diretriz 23: não engolir calado)."""
    try:
        with banco.dw() as c:
            c.execute("""insert into governanca.auditoria (email, ferramenta, argumentos, desfecho, detalhe, duracao_ms)
                         values (%s, %s, %s::jsonb, %s, %s, %s)""",
                      (email or "?", ferramenta, json.dumps(_limpar(argumentos or {}), ensure_ascii=False, default=str),
                       desfecho, (detalhe or "")[:2000], duracao_ms))
    except Exception:
        log.exception("falha ao gravar auditoria de %s/%s", email, ferramenta)


def listar(email: str | None = None, ferramenta: str | None = None, desfecho: str | None = None,
           dias: int = 7, limite: int = 100) -> list[dict]:
    filtros, params = ["em > now() - make_interval(days => %s)"], [max(1, min(int(dias), 400))]
    if email:
        filtros.append("email = %s")
        params.append(email.strip().lower())
    if ferramenta:
        filtros.append("ferramenta = %s")
        params.append(ferramenta)
    if desfecho:
        filtros.append("desfecho = %s")
        params.append(desfecho)
    params.append(max(1, min(int(limite), 200)))
    with banco.dw() as c:
        return c.execute(f"""select id, em, email, ferramenta, argumentos, desfecho, detalhe, duracao_ms
                             from governanca.auditoria where {' and '.join(filtros)} order by em desc limit %s""",
                         params).fetchall()
