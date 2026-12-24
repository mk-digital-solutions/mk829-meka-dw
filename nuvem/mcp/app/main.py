"""Servidor MCP do Meka DW: OAuth próprio + endpoint MCP + reconciliação periódica do acesso.

    uvicorn main:app --host 0.0.0.0 --port 8090   (só na datahub-net; a borda expõe /mcp, /oauth/* e /.well-known/*)
"""
from __future__ import annotations

import logging
import threading
import time

from fastapi import FastAPI

import banco
import config
import contrib
import guarda
import oauth
import papeis
import servidor

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mcp")

app = FastAPI(title="Meka DW MCP", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(oauth.router)
app.include_router(servidor.router)
app.add_middleware(guarda.Guarda)


@app.get("/mcp-saude")
def saude():
    return {"ok": True}


def _reconciliar():
    while True:
        time.sleep(config.RECONCILIAR_S)
        try:
            r = papeis.sincronizar()
            if r.get("lista_da_borda_mudou") or r.get("airflow"):
                log.info("reconciliação: %s", r)
            with banco.dw() as c:  # limpeza do OAuth
                c.execute("delete from governanca.oauth_codigos where expira_em < now() - interval '1 day'")
                c.execute("delete from governanca.oauth_tokens where expira_em < now() - interval '7 days'")
        except Exception:
            log.exception("reconciliação falhou")


@app.on_event("startup")
def iniciar():
    banco.migrar()
    n = papeis.semear()
    if n:
        log.info("governança semeada com %s pessoas", n)
    contrib.preparar_papel()
    log.info("sincronização inicial: %s", papeis.sincronizar())
    if not config.TESTE:
        threading.Thread(target=_reconciliar, daemon=True, name="reconciliar").start()
