"""Servidor de autorização OAuth 2.1 do MCP do Meka DW (modo oauth_broker do Meka Gateway).

Segue o procedimento `app-google-login-mcp-gateway` do Meka Gateway e a decisão 007 do Meka Kaizen:
  - descoberta RFC 9728 / RFC 8414;
  - registro dinâmico RFC 7591 só de cliente público, PKCE S256 obrigatório, redirect com igualdade exata ao callback
    do gateway (OAUTH_CLIENT_REDIRECT_URIS);
  - o "login" é o Google da borda: o /oauth/authorize fica atrás do oauth2-proxy (mesmo cliente Google do site,
    que já exige e-mail verificado e a lista de acesso). O nginx manda o e-mail em X-Auth-Request-Email e o segredo
    da borda em X-Borda-Segredo; sem o segredo certo o e-mail é ignorado. Fora do /oauth/authorize nenhum
    cabeçalho de identidade vale;
  - além da borda, o consentimento exige domínio da casa e papel em governanca.papeis;
  - code de uso único (5 min) preso a cliente, redirect, desafio e pessoa; access de 1 h; refresh de 90 dias com
    rotação, e o reuso de um refresh antigo revoga a concessão inteira; tokens opacos guardados em sha256;
  - CSRF do consentimento por HMAC (e-mail, cliente, desafio, data), válido por 10 minutos.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import logging
import re
import secrets
import time
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import auditoria
import banco
import config
import guarda
import papeis

router = APIRouter()
log = logging.getLogger("mcp.oauth")

DESAFIO_RE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER_RE = re.compile(r"[A-Za-z0-9._~-]{43,128}")
SEM_CACHE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def _s256(v: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def _erro(status, erro, descricao):
    return JSONResponse({"error": erro, "error_description": descricao}, status_code=status, headers=SEM_CACHE)


# ---------------- descoberta ----------------
def _recurso():
    return {"resource": config.MCP_RESOURCE, "authorization_servers": [config.ISSUER],
            "scopes_supported": [config.OAUTH_SCOPE], "bearer_methods_supported": ["header"],
            "resource_name": "Meka DW"}


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def recurso_protegido():
    return _recurso()


@router.get("/.well-known/oauth-authorization-server")
def metadados_as():
    return {
        "issuer": config.ISSUER,
        "authorization_endpoint": config.ISSUER + "/oauth/authorize",
        "token_endpoint": config.ISSUER + "/oauth/token",
        "registration_endpoint": config.ISSUER + "/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [config.OAUTH_SCOPE],
        "response_modes_supported": ["query"],
    }


# ---------------- registro dinâmico ----------------
@router.post("/oauth/register")
async def registrar(request: Request):
    try:
        corpo = await request.json()
    except Exception:
        return _erro(400, "invalid_client_metadata", "corpo JSON inválido")
    if not isinstance(corpo, dict):
        return _erro(400, "invalid_client_metadata", "corpo JSON inválido")
    uris = corpo.get("redirect_uris") or []
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and u in config.OAUTH_CLIENT_REDIRECT_URIS for u in uris):
        return _erro(400, "invalid_redirect_uri", "redirect_uris devem ser exatamente o callback do Meka Gateway ("
                     + ", ".join(sorted(config.OAUTH_CLIENT_REDIRECT_URIS)) + ")")
    if corpo.get("token_endpoint_auth_method", "none") != "none":
        return _erro(400, "invalid_client_metadata", "apenas clientes públicos (token_endpoint_auth_method=none)")
    grants = corpo.get("grant_types") or ["authorization_code"]
    if not isinstance(grants, list) or not set(grants) <= {"authorization_code", "refresh_token"}:
        return _erro(400, "invalid_client_metadata", "grant_types permitidos: authorization_code, refresh_token")
    if not guarda.REGISTROS.bater(guarda.ip(request)):
        return _erro(429, "too_many_requests", "registros demais deste endereço na última hora")
    client_id = "dwc_" + secrets.token_urlsafe(18)
    nome = str(corpo.get("client_name") or "")[:120]
    with banco.dw() as c:
        # cliente registrado e nunca usado em 24 h sai (decisão 007 do Kaizen)
        c.execute("delete from governanca.oauth_clientes where usado_em is null and criado_em < now() - interval '24 hours'")
        c.execute("insert into governanca.oauth_clientes (client_id, nome, redirect_uris) values (%s, %s, %s)",
                  (client_id, nome, uris))
    return JSONResponse({
        "client_id": client_id, "client_id_issued_at": int(time.time()), "client_name": nome, "redirect_uris": uris,
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none", "scope": config.OAUTH_SCOPE,
    }, status_code=201, headers=SEM_CACHE)


def _cliente(client_id: str):
    if not client_id:
        return None
    with banco.dw() as c:
        return c.execute("select * from governanca.oauth_clientes where client_id = %s", (client_id,)).fetchone()


# ---------------- autorização ----------------
def pessoa_da_borda(request: Request) -> str | None:
    """O e-mail que a borda autenticou, só com o segredo da borda junto; senão None."""
    segredo = request.headers.get("x-borda-segredo", "")
    if not hmac.compare_digest(segredo.encode(), config.BORDA_SEGREDO.encode()):
        return None
    email = request.headers.get("x-auth-request-email", "").strip().lower()
    if "@" not in email or email.rsplit("@", 1)[1] not in config.DOMINIOS:
        return None
    return email


PAGINA = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Meka DW · autorizar</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{font-family:system-ui,sans-serif;background:#f5f6f8;color:#1d2433;margin:0}}
main{{max-width:520px;margin:8vh auto;background:#fff;border-radius:12px;padding:32px;box-shadow:0 2px 12px #0001}}
h1{{font-size:20px;margin:0 0 12px}}p{{line-height:1.5}}.e{{font-weight:600}}
button{{font-size:15px;padding:10px 20px;border-radius:8px;border:0;cursor:pointer;margin-right:8px}}
.ok{{background:#0b5cad;color:#fff}}.nao{{background:#e4e7ec}}small{{color:#5b6475}}</style></head>
<body><main>{corpo}</main></body></html>"""


def _pagina(status: int, titulo: str, texto: str, extra: str = "") -> HTMLResponse:
    corpo = f"<h1>{html.escape(titulo)}</h1><p>{texto}</p>{extra}"
    return HTMLResponse(PAGINA.format(corpo=corpo), status_code=status, headers=SEM_CACHE)


def _csrf(email, client_id, desafio, ts=None):
    ts = int(time.time()) if ts is None else ts
    msg = f"{email}|{client_id}|{desafio}|{ts}".encode()
    return f"{ts}." + hmac.new(config.SECRET.encode(), msg, hashlib.sha256).hexdigest()


def _csrf_ok(csrf, email, client_id, desafio) -> str:
    ts = csrf.split(".", 1)[0]
    if not (ts.isascii() and ts.isdigit() and len(ts) < 12):
        return "invalido"
    if not hmac.compare_digest(csrf.encode(), _csrf(email, client_id, desafio, int(ts)).encode()):
        return "invalido"
    return "ok" if -60 <= time.time() - int(ts) <= config.CSRF_TTL_S else "expirado"


def _redirecionar(uri, **params):
    return RedirectResponse(uri + ("&" if "?" in uri else "?") + urlencode(params), status_code=303, headers=SEM_CACHE)


def _sem_papel(email):
    return _pagina(403, "Sem acesso ao Meka DW",
                   f"A conta <span class='e'>{html.escape(email)}</span> não tem papel no Meka DW "
                   "(peça o papel leitor no Agiliza, setor Cibersegurança, " + html.escape(papeis.TIPO_AGILIZA) + ").")


@router.get("/oauth/authorize")
def autorizar_form(request: Request):
    email = pessoa_da_borda(request)
    if not email:
        return _pagina(401, "Entre pelo Meka DW", "Este endereço só funciona pelo login Google de dw.mekatronik.com.br.")
    q = request.query_params
    cli = _cliente(q.get("client_id", ""))
    if not cli:
        return _pagina(400, "Pedido inválido", "client_id desconhecido: o Meka Gateway precisa registrar-se primeiro.")
    redirect_uri = q.get("redirect_uri", "")
    if redirect_uri not in cli["redirect_uris"]:
        return _pagina(400, "Pedido inválido", "redirect_uri não corresponde ao cliente registrado.")
    state = q.get("state", "")
    if q.get("response_type") != "code":
        return _redirecionar(redirect_uri, error="unsupported_response_type", state=state)
    desafio = q.get("code_challenge", "")
    if not DESAFIO_RE.fullmatch(desafio) or q.get("code_challenge_method") != "S256":
        return _redirecionar(redirect_uri, error="invalid_request", error_description="PKCE S256 obrigatório", state=state)
    papel = papeis.papel_de(email)
    if not papel:
        auditoria.registrar(email, "oauth_consentimento", {"client_id": cli["client_id"]}, "recusa", "sem papel no DW")
        return _sem_papel(email)
    e = html.escape
    form = (f"<form method='post' action='/oauth/authorize'>"
            f"<input type='hidden' name='csrf' value='{e(_csrf(email, cli['client_id'], desafio))}'>"
            f"<input type='hidden' name='client_id' value='{e(cli['client_id'])}'>"
            f"<input type='hidden' name='redirect_uri' value='{e(redirect_uri)}'>"
            f"<input type='hidden' name='state' value='{e(state)}'>"
            f"<input type='hidden' name='code_challenge' value='{e(desafio)}'>"
            "<button class='ok' name='decisao' value='permitir'>Permitir</button>"
            "<button class='nao' name='decisao' value='negar'>Negar</button></form>"
            f"<p><small>Retorno: {e(redirect_uri)}</small></p>")
    texto = (f"<span class='e'>{e(cli['nome'] or 'Um cliente')}</span> quer usar o Meka DW em nome de "
             f"<span class='e'>{e(email)}</span> (papel <span class='e'>{e(papel)}</span>). Cada ferramenta roda com "
             "o seu papel e fica na auditoria do DW.")
    return _pagina(200, "Conectar o Meka DW", texto, form)


@router.post("/oauth/authorize")
async def autorizar_decidir(request: Request):
    email = pessoa_da_borda(request)
    if not email:
        return _pagina(401, "Entre pelo Meka DW", "Este endereço só funciona pelo login Google de dw.mekatronik.com.br.")
    f = await request.form()
    g = lambda k: f.get(k, "") if isinstance(f.get(k, ""), str) else ""  # noqa: E731
    client_id, redirect_uri, state, desafio = g("client_id"), g("redirect_uri"), g("state"), g("code_challenge")
    estado = _csrf_ok(g("csrf"), email, client_id, desafio)
    if estado == "expirado":
        return _pagina(400, "Pedido expirado", "O pedido de autorização vale 10 minutos. Volte ao Meka Gateway e conecte de novo.")
    if estado != "ok":
        return _erro(400, "invalid_request", "sessão de consentimento inválida")
    if not DESAFIO_RE.fullmatch(desafio):
        return _erro(400, "invalid_request", "code_challenge inválido")
    cli = _cliente(client_id)
    if not cli or redirect_uri not in cli["redirect_uris"]:
        return _erro(400, "invalid_client", "cliente ou redirect_uri inválido")
    if g("decisao") != "permitir":
        auditoria.registrar(email, "oauth_consentimento", {"client_id": client_id}, "recusa", "a pessoa negou")
        return _redirecionar(redirect_uri, error="access_denied", state=state)
    if not papeis.papel_de(email):
        return _sem_papel(email)
    codigo = secrets.token_urlsafe(32)
    with banco.dw() as c:
        c.execute("""insert into governanca.oauth_codigos
                     (codigo_hash, client_id, email, redirect_uri, code_challenge, escopo, expira_em)
                     values (%s, %s, %s, %s, %s, %s, now() + make_interval(secs => %s))""",
                  (hash_token(codigo), client_id, email, redirect_uri, desafio, config.OAUTH_SCOPE, config.AUTH_CODE_TTL_S))
    auditoria.registrar(email, "oauth_consentimento", {"client_id": client_id, "cliente": cli["nome"]}, "ok", "permitiu")
    return _redirecionar(redirect_uri, code=codigo, state=state)


# ---------------- token ----------------
def _par():
    return "dwa_" + secrets.token_urlsafe(32), "dwr_" + secrets.token_urlsafe(32)


def _resposta_token(access, refresh, escopo):
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": config.ACCESS_TOKEN_TTL_S,
                         "refresh_token": refresh, "scope": escopo}, headers=SEM_CACHE)


def _inserir_tokens(c, concessao, client_id, email, escopo, access, refresh):
    for tipo, tok, ttl in (("access", access, config.ACCESS_TOKEN_TTL_S), ("refresh", refresh, config.REFRESH_TOKEN_TTL_S)):
        c.execute("""insert into governanca.oauth_tokens (tipo, token_hash, concessao, client_id, email, escopo, expira_em)
                     values (%s, %s, %s, %s, %s, %s, now() + make_interval(secs => %s))""",
                  (tipo, hash_token(tok), concessao, client_id, email, escopo, ttl))


def _reuso(row):
    with banco.dw() as c:
        c.execute("update governanca.oauth_tokens set revogado = true where concessao = %s", (row["concessao"],))
    log.warning("refresh reutilizado: concessão %s… revogada (%s)", row["concessao"][:6], row["email"])
    auditoria.registrar(row["email"], "oauth_refresh", {"client_id": row["client_id"]}, "recusa", "refresh reutilizado, concessão revogada")
    return _erro(400, "invalid_grant", "refresh_token já utilizado; a autorização foi revogada")


@router.post("/oauth/token")
async def token(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        return _erro(415, "invalid_request", "use Content-Type application/x-www-form-urlencoded")
    f = await request.form()
    g = lambda k: f.get(k, "") if isinstance(f.get(k, ""), str) else ""  # noqa: E731
    client_id = g("client_id")
    if not _cliente(client_id):
        return _erro(401, "invalid_client", "client_id desconhecido")
    tipo = g("grant_type")
    if tipo == "authorization_code":
        codigo, verifier = g("code"), g("code_verifier")
        with banco.dw() as c:
            row = c.execute("""update governanca.oauth_codigos set usado = true
                               where codigo_hash = %s and not usado and expira_em > now() returning *""",
                            (hash_token(codigo),)).fetchone() if codigo else None
        if not row or row["client_id"] != client_id:
            return _erro(400, "invalid_grant", "código inválido, usado ou expirado")
        if g("redirect_uri") != row["redirect_uri"]:
            return _erro(400, "invalid_grant", "redirect_uri diferente do pedido de autorização")
        if not VERIFIER_RE.fullmatch(verifier) or not hmac.compare_digest(_s256(verifier), row["code_challenge"]):
            return _erro(400, "invalid_grant", "code_verifier não confere (PKCE)")
        access, refresh = _par()
        with banco.dw() as c:
            _inserir_tokens(c, secrets.token_urlsafe(12), client_id, row["email"], row["escopo"], access, refresh)
            c.execute("update governanca.oauth_clientes set usado_em = now() where client_id = %s", (client_id,))
        return _resposta_token(access, refresh, row["escopo"])
    if tipo == "refresh_token":
        rt = g("refresh_token")
        with banco.dw() as c:
            row = c.execute("select * from governanca.oauth_tokens where tipo = 'refresh' and token_hash = %s",
                            (hash_token(rt),)).fetchone() if rt else None
        if not row or row["client_id"] != client_id:
            return _erro(400, "invalid_grant", "refresh_token inválido")
        if row["revogado"]:
            return _reuso(row)
        if row["expira_em"].timestamp() < time.time():
            return _erro(400, "invalid_grant", "refresh_token expirado")
        access, refresh = _par()
        with banco.dw() as c:
            girou = c.execute("update governanca.oauth_tokens set revogado = true where id = %s and not revogado returning id",
                              (row["id"],)).fetchone()
            if girou:
                c.execute("update governanca.oauth_tokens set revogado = true where concessao = %s and tipo = 'access'",
                          (row["concessao"],))
                _inserir_tokens(c, row["concessao"], client_id, row["email"], row["escopo"], access, refresh)
        if not girou:
            return _reuso(row)
        return _resposta_token(access, refresh, row["escopo"])
    return _erro(400, "unsupported_grant_type", "use authorization_code ou refresh_token")


def email_do_bearer(authorization: str) -> str | None:
    partes = (authorization or "").split(" ", 1)
    if len(partes) != 2 or partes[0].lower() != "bearer" or not partes[1].strip():
        return None
    with banco.dw() as c:
        row = c.execute("""update governanca.oauth_tokens set usado_em = now()
                           where tipo = 'access' and token_hash = %s and not revogado and expira_em > now()
                           returning email""", (hash_token(partes[1].strip()),)).fetchone()
    return row["email"] if row else None


def revogar_tokens_de(email: str) -> int:
    """Quem perde o acesso perde também as conexões MCP (chamado pela revogação de papel)."""
    with banco.dw() as c:
        return c.execute("update governanca.oauth_tokens set revogado = true where email = %s and not revogado",
                         (email,)).rowcount
