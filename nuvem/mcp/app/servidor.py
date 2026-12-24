"""Endpoint MCP (Streamable HTTP, protocolo 2025-03-26, respostas JSON, sem estado) consumido pelo Meka Gateway.

Cada pedido traz o token OAuth da pessoa: cada ferramenta roda como ela, com o papel dela no DW, e cada chamada
fica em governanca.auditoria. Recusa vira `isError: true` com a mensagem; erro interno nunca devolve traceback.
"""
from __future__ import annotations

import json
import logging
import time

import anyio.from_thread
import psycopg
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

import airflow_api
import auditoria
import config
import ferramentas
import guarda
import nao_confiavel
import oauth
import papeis

router = APIRouter()
log = logging.getLogger("mcp.servidor")

PROTOCOLO = "2025-03-26"
SERVIDOR = {"name": "meka-dw", "version": "1.0"}
INSTRUCOES = ("Meka DW: o Data Warehouse interno da Mekatronik (Claude-byte extrai planilhas, Flowup e Agiliza; dbt "
              "transforma em raw, stg, int e mart; o Power BI e a Planilha de Gestão consomem). Cada chamada roda com o "
              "papel da pessoa no DW (admin, elevado, gestao ou leitor). Comece por painel_ver_saude, "
              "catalogo_buscar_tabela ou airflow_listar_dags. Escritas pedem confirmação da pessoa. " + nao_confiavel.AVISO)
MAX_RESPOSTA = 100_000
MAX_LOTE = 10


def _www():
    return {"WWW-Authenticate": f'Bearer resource_metadata="{config.ISSUER}/.well-known/oauth-protected-resource"'}


def nao_autorizado():
    return JSONResponse({"error": "unauthorized"}, status_code=401, headers=_www())


def _erro_rpc(mid, codigo, msg):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": codigo, "message": msg}}


def _resultado(mid, texto, erro):
    res = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": texto}], "isError": erro}}
    tam = len(json.dumps(res, ensure_ascii=False).encode())
    if tam >= MAX_RESPOSTA:
        res["result"] = {"content": [{"type": "text", "text": f"Resposta grande demais ({tam // 1000} KB; limite "
                         f"{MAX_RESPOSTA // 1000} KB). Peça menos (filtro, limite menor)."}], "isError": True}
    return res


def _chamar(email, mid, params):
    nome = params.get("name", "")
    if not isinstance(nome, str) or nome not in ferramentas.POR_NOME:
        return _erro_rpc(mid, -32602, f"ferramenta desconhecida: {str(nome)[:100]}")
    args = params.get("arguments") or {}
    if not guarda.CHAMADAS.bater(email):
        return _resultado(mid, "Chamadas demais em pouco tempo (limite de 120 por minuto). Espere um pouco.", True)
    escrita = not ferramentas.POR_NOME[nome]["annotations"]["readOnlyHint"]
    if escrita and not guarda.ESCRITAS.bater(email):
        return _resultado(mid, "Escritas demais em pouco tempo (limite de 30 a cada 10 minutos). Espere um pouco.", True)
    t0 = time.time()
    ms = lambda: int((time.time() - t0) * 1000)  # noqa: E731
    try:
        texto = ferramentas.executar(email, nome, args)
        auditoria.registrar(email, nome, args, "ok", "", ms())
        return _resultado(mid, texto, False)
    except papeis.Recusa as e:
        auditoria.registrar(email, nome, args if isinstance(args, dict) else {}, "recusa", str(e), ms())
        return _resultado(mid, str(e), True)
    except airflow_api.ErroAirflow as e:
        auditoria.registrar(email, nome, args, "erro", str(e), ms())
        return _resultado(mid, str(e)[:1500], True)
    except psycopg.Error as e:
        primeira = (str(e).strip().splitlines() or ["erro do banco"])[0][:500]
        auditoria.registrar(email, nome, args, "erro", primeira, ms())
        return _resultado(mid, f"O banco recusou: {primeira}", True)
    except Exception as e:
        log.error("ferramenta %s falhou para %s: %r", nome, email, e, exc_info=True)
        auditoria.registrar(email, nome, args if isinstance(args, dict) else {}, "erro", type(e).__name__, ms())
        return _resultado(mid, f"erro interno ao executar {nome}: {type(e).__name__}", True)


def _tratar(email, msg):
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _erro_rpc(msg.get("id") if isinstance(msg, dict) else None, -32600, "pedido JSON-RPC inválido")
    metodo, mid = msg["method"], msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if metodo.startswith("notifications/"):
        return None
    if metodo == "initialize":
        proto = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": proto if isinstance(proto, str) and proto else PROTOCOLO,
            "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVIDOR, "instructions": INSTRUCOES}}
    if metodo == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if metodo == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": ferramentas.TOOLS}}
    if metodo == "tools/call":
        return _chamar(email, mid, params)
    return _erro_rpc(mid, -32601, f"método não suportado: {metodo}")


@router.post("/mcp")
def mcp_post(request: Request):
    email = oauth.email_do_bearer(request.headers.get("authorization", ""))
    if not email:
        return nao_autorizado()
    try:
        corpo = anyio.from_thread.run(request.json)
    except Exception:
        return JSONResponse(_erro_rpc(None, -32700, "JSON inválido"), status_code=400)
    if isinstance(corpo, list):
        if len(corpo) > MAX_LOTE:
            return JSONResponse(_erro_rpc(None, -32600, f"lote grande demais (máximo {MAX_LOTE})"), status_code=400)
        out = [r for r in (_tratar(email, m) for m in corpo) if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    r = _tratar(email, corpo)
    return Response(status_code=202) if r is None else JSONResponse(r)


@router.get("/mcp")
def mcp_get(request: Request):
    if not oauth.email_do_bearer(request.headers.get("authorization", "")):
        return nao_autorizado()
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.delete("/mcp")
def mcp_delete():
    return Response(status_code=200)
