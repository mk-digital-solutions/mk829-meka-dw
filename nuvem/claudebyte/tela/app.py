"""Tela de cadastro do Claude-byte, servida em https://dw.mekatronik.com.br/claudebyte/ pela borda.

A borda (nginx + oauth2-proxy) tira o prefixo /claudebyte/ e põe X-Auth-Request-Email com o e-mail do
Google de quem entrou; sem esse cabeçalho, nada responde. O container não publica porta: só a borda o
alcança, pela datahub-net. Toda regra mora em claudebyte/servico.py, que o MCP também chama.

    uvicorn tela.app:app --host 0.0.0.0 --port 8000   (de dentro de nuvem/claudebyte)
"""
from __future__ import annotations

from pathlib import Path

from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from claudebyte import servico

AQUI = Path(__file__).resolve().parent
app = FastAPI(title="Claude-byte", docs_url=None, redoc_url=None, openapi_url=None)


def _quem(req: Request) -> str | None:
    e = (req.headers.get("x-auth-request-email") or "").strip().lower()
    return e or None


@app.middleware("http")
async def so_pela_borda(req: Request, chamar):
    if req.url.path != "/saude" and not _quem(req):
        return JSONResponse({"erro": "entre pelo https://dw.mekatronik.com.br (login Google)"}, status_code=401)
    return await chamar(req)


@app.exception_handler(servico.ErroServico)
async def erro_de_uso(req: Request, e: servico.ErroServico):
    return JSONResponse({"erro": str(e), "detalhe": e.detalhe}, status_code=e.codigo)


@app.get("/saude")
def saude():
    return {"ok": True}


@app.get("/")
def pagina():
    return FileResponse(AQUI / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/eu")
def eu(req: Request):
    return {"email": _quem(req), "conta_servico": servico.google.conta_servico()}


@app.get("/api/presets")
def presets():
    return servico.listar_presets()


@app.get("/api/fontes")
def fontes(texto: str | None = None, tipo: str | None = None, somente_ativas: bool = False):
    return servico.listar_fontes(texto=texto, tipo=tipo, somente_ativas=somente_ativas)


@app.post("/api/validar")
def validar(proposta: dict = Body(...)):
    return servico.validar_fonte(proposta)


@app.post("/api/cadastrar")
def cadastrar(req: Request, proposta: dict = Body(...)):
    trazer = bool(proposta.pop("trazer_agora", True))
    return servico.cadastrar_fonte(proposta, por=_quem(req), trazer_agora=trazer)


@app.post("/api/fontes/{nome}/desativar")
def desativar(nome: str, req: Request, corpo: dict | None = Body(None)):
    return servico.desativar_fonte(nome, por=_quem(req), motivo=(corpo or {}).get("motivo"))


@app.post("/api/fontes/{nome}/reativar")
def reativar(nome: str, req: Request):
    return servico.reativar_fonte(nome, por=_quem(req))


@app.post("/api/fontes/{nome}/rodar")
def rodar_agora(nome: str, req: Request):
    return servico.rodar_fonte(nome, por=_quem(req))


@app.get("/api/fontes/{nome}/resultado")
def resultado(nome: str):
    return servico.ver_resultado(nome)


@app.get("/api/auditoria")
def auditoria(limite: int = 50, fonte: str | None = None):
    return servico.ver_auditoria(limite=limite, fonte=fonte)
