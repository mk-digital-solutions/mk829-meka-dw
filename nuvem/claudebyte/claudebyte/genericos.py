"""Fontes genéricas do Claude-byte (seção `fontes:` do fontes.yaml): API JSON e CSV por URL.

MySQL e OData genéricos reaproveitam mysql.py e odata.py. Segredo nunca vem do fontes.yaml: a entrada
guarda só o nome da variável de ambiente (url_env, token_env, usuario_env, senha_env), e o valor fica
no .env da VM. Toda leitura tem `limite` para a conferência da tela ler só uma amostra.
"""
from __future__ import annotations

import csv
import io
import json
import os

import requests

from .destino import Lote, nome_airbyte

TIMEOUT = 120


def segredo(nome_env: str | None) -> str | None:
    if not nome_env:
        return None
    return os.environ.get(nome_env)


def _caminho(corpo, caminho: str | None):
    if not caminho:
        return corpo
    atual = corpo
    for parte in caminho.split("."):
        if isinstance(atual, dict) and parte in atual:
            atual = atual[parte]
        else:
            raise ValueError(f"o caminho '{caminho}' não existe no JSON (parou em '{parte}')")
    return atual


def itens_api_json(url: str, caminho: str | None = None, token: str | None = None) -> list[dict]:
    cab = {"Accept": "application/json"}
    if token:
        cab["Authorization"] = f"Bearer {token}"
    r = requests.get(url, headers=cab, timeout=TIMEOUT)
    r.raise_for_status()
    lista = _caminho(r.json(), caminho)
    if isinstance(lista, dict):
        lista = [lista]
    if not isinstance(lista, list):
        raise ValueError("o JSON no caminho indicado não é uma lista de objetos")
    return [x if isinstance(x, dict) else {"valor": x} for x in lista]


def lote_api_json(fonte: dict, limite: int | None = None) -> Lote:
    itens = itens_api_json(fonte["url"], fonte.get("caminho"), segredo(fonte.get("token_env")))
    if limite:
        itens = itens[:limite]
    colunas: list[str] = []
    for it in itens:
        for k in it:
            if k not in colunas:
                colunas.append(k)
    tipos, linhas = {}, []
    for it in itens:
        linha = []
        for c in colunas:
            v = it.get(c)
            if isinstance(v, (dict, list)):
                tipos[c] = "jsonb"
                v = json.dumps(v, ensure_ascii=False)
            elif v is not None and not isinstance(v, str):
                v = json.dumps(v) if isinstance(v, bool) else str(v)
            linha.append(v)
        linhas.append(linha)
    nomes = [nome_airbyte(c) for c in colunas]
    tipos = {nome_airbyte(c): t for c, t in tipos.items()}
    return Lote(schema=fonte["schema"], tabela=fonte["tabela"], colunas=nomes, tipos=tipos, linhas=linhas)


def lote_csv_url(fonte: dict, limite: int | None = None) -> Lote:
    r = requests.get(fonte["url"], timeout=TIMEOUT)
    r.raise_for_status()
    r.encoding = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else "utf-8"
    texto = r.text.lstrip("\ufeff")
    sep = fonte.get("separador") or None
    if not sep:
        try:
            sep = csv.Sniffer().sniff(texto[:5000], delimiters=",;\t|").delimiter
        except csv.Error:
            sep = ","
    leitor = csv.reader(io.StringIO(texto), delimiter=sep)
    cab = next(leitor, [])
    pos = [(i, nome_airbyte(h)) for i, h in enumerate(cab) if h.strip()]
    linhas = []
    for n, linha in enumerate(leitor):
        if limite and n >= limite:
            break
        vals = [(linha[i] if i < len(linha) and linha[i].strip() else None) for i, _ in pos]
        if any(v is not None for v in vals):
            linhas.append(vals)
    return Lote(schema=fonte["schema"], tabela=fonte["tabela"], colunas=[c for _, c in pos], linhas=linhas)


def lote_odata(fonte: dict, limite: int | None = None) -> Lote:
    from . import odata

    url = segredo(fonte.get("url_env")) or fonte.get("url")
    if not url:
        raise ValueError(f"variável {fonte.get('url_env')} vazia no ambiente")
    if limite:  # amostra: uma página só, sem seguir o nextLink
        s = requests.Session()
        u = segredo(fonte.get("usuario_env"))
        if u:
            s.auth = (u, segredo(fonte.get("senha_env")) or "")
        params = {"$top": limite, **({"$expand": fonte["expand"]} if fonte.get("expand") else {})}
        rr = s.get(url, params=params, headers={"Accept": "application/json"}, timeout=TIMEOUT)
        rr.raise_for_status()
        corpo = rr.json()
        itens = corpo.get("value", corpo if isinstance(corpo, list) else [])
        return odata.lote_da_entidade(fonte["schema"], fonte["tabela"], itens=itens)
    return odata.lote_da_entidade(fonte["schema"], fonte["tabela"], url=url, expand=fonte.get("expand"),
                                  usuario=segredo(fonte.get("usuario_env")) or "",
                                  senha=segredo(fonte.get("senha_env")))


def lotes_mysql(fonte: dict, limite: int | None = None) -> list[Lote]:
    from . import mysql

    url = segredo(fonte.get("url_env"))
    if not url:
        raise ValueError(f"variável {fonte.get('url_env')} vazia no ambiente")
    conn = mysql.conectar(url)
    try:
        if limite:  # amostra: só confere que cada tabela existe e lê as colunas, sem copiar
            out = []
            with conn.cursor() as cur:
                for t in fonte["tabelas"]:
                    cur.execute("""select column_name from information_schema.columns
                                   where table_schema = database() and table_name = %s order by ordinal_position""", (t,))
                    cols = [r[0] for r in cur.fetchall()]
                    if not cols:
                        raise ValueError(f"tabela {t} não existe no banco")
                    out.append(Lote(schema=fonte["schema"], tabela=fonte.get("prefixo", "") + t.lower(), colunas=cols))
            return out
        return [mysql.lote_da_tabela(conn, t, fonte["schema"], fonte.get("prefixo", ""), (fonte.get("colunas") or {}).get(t))
                for t in fonte["tabelas"]]
    finally:
        conn.close()


def lotes(fonte: dict, limite: int | None = None) -> list[Lote]:
    tipo = fonte["tipo"]
    if tipo == "api_json":
        return [lote_api_json(fonte, limite)]
    if tipo == "csv_url":
        return [lote_csv_url(fonte, limite)]
    if tipo == "odata":
        return [lote_odata(fonte, limite)]
    if tipo == "mysql":
        return lotes_mysql(fonte, limite)
    raise ValueError(f"tipo de fonte desconhecido: {tipo}")
