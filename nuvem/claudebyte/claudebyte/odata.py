"""Extrator OData (Agilizatronik) no lugar do conector do Connector Builder do Airbyte.

Destino: raw_agilizatronik.fct_Meka_OData_Agilizatronik. Objetos e listas aninhados viram jsonb
(o dbt usa jsonb_array_elements em Followers/Accountables e ->> em Department, TicketType,
RequesterDepartment). Paginação por @odata.nextLink, com $top/$skip como reserva.
"""
from __future__ import annotations

import json
import os

import requests

from .destino import Lote


def ler_entidade(url: str, usuario: str | None, senha: str | None, pagina: int = 1000, expand: str | None = None):
    sess = requests.Session()
    if usuario:
        sess.auth = (usuario, senha or "")
    sess.headers["Accept"] = "application/json"
    params = {"$top": pagina}
    if expand:
        params["$expand"] = expand
    itens, skip, prox = [], 0, url
    while prox:
        r = sess.get(prox, params=params if prox == url or "$skip" in params else None, timeout=120)
        r.raise_for_status()
        corpo = r.json()
        lote = corpo.get("value", corpo if isinstance(corpo, list) else [])
        itens.extend(lote)
        if corpo.get("@odata.nextLink"):
            prox, params = corpo["@odata.nextLink"], {}
        elif len(lote) == pagina:
            skip += pagina
            params = {"$top": pagina, "$skip": skip, **({"$expand": expand} if expand else {})}
            prox = url
        else:
            prox = None
    return itens


def lote_da_entidade(schema: str, tabela: str, url: str | None = None, expand: str | None = None,
                     colunas: list[str] | None = None, usuario: str | None = None, senha: str | None = None,
                     itens: list[dict] | None = None) -> Lote:
    """Sem usuario/senha, usa os do Agilizatronik (AGILIZA_ODATA_USER/PASSWORD), como sempre fez.
    `itens` já lidos (por exemplo de uma API JSON genérica) pulam a leitura."""
    if itens is None:
        if usuario is None:
            usuario, senha = os.environ.get("AGILIZA_ODATA_USER"), os.environ.get("AGILIZA_ODATA_PASSWORD")
        itens = ler_entidade(url or os.environ["AGILIZA_ODATA_URL"], usuario, senha, expand=expand)
    if colunas is None:
        colunas = []
        for it in itens:
            for k in it:
                if not k.startswith("@") and k not in colunas:
                    colunas.append(k)
    tipos = {}
    linhas = []
    for it in itens:
        linha = []
        for c in colunas:
            v = it.get(c)
            if isinstance(v, (dict, list)):
                tipos[c] = "jsonb"
                v = json.dumps(v, ensure_ascii=False)
            linha.append(v)
        linhas.append(linha)
    return Lote(schema=schema, tabela=tabela, colunas=colunas, tipos=tipos, linhas=linhas)
