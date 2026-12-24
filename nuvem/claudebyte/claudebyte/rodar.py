"""Ponto de entrada do Claude-byte: lê fontes.yaml e grava cada fonte no DW.

    python -m claudebyte.rodar sheets [nome ...]
    python -m claudebyte.rodar flowup
    python -m claudebyte.rodar odata

As DAGs (airflow/dags/claudebyte_*.py) chamam as mesmas funções, uma task por fonte.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

from . import destino

CONFIG = Path(os.environ.get("CLAUDEBYTE_CONFIG", Path(__file__).resolve().parent.parent / "fontes.yaml"))


def config() -> dict:
    if not CONFIG.exists():
        return {}
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}


def fontes_sheets(somente_ativas: bool = True) -> list[dict]:
    return [f for f in config().get("sheets", []) if f.get("ativo", True) or not somente_ativas]


def rodar_planilha(fonte: dict) -> dict:
    from . import sheets

    conn = destino.conectar()
    destino.preparar_controle(conn)
    sync_id = destino.novo_sync_id(conn)
    conn.commit()
    resultado, erros = {}, []
    existentes = set(sheets.abas(fonte["spreadsheet_id"]))
    pedidas = [a if isinstance(a, str) else a["aba"] for a in fonte["abas"]]
    dados = sheets.ler_abas(fonte["spreadsheet_id"], [a for a in pedidas if a in existentes])
    for aba in fonte["abas"]:
        nome_aba = aba if isinstance(aba, str) else aba["aba"]
        tabela = (aba.get("tabela") if isinstance(aba, dict) else None) or (
            destino.nome_airbyte(fonte.get("prefixo", "") + nome_aba)
        )
        if nome_aba not in existentes:
            erros.append(f"aba '{nome_aba}' não existe")
            continue
        catalogo = aba.get("colunas") if isinstance(aba, dict) else None
        lote = sheets.lote_da_aba(fonte["spreadsheet_id"], nome_aba, fonte["schema"], tabela, catalogo, dados[nome_aba])
        resultado[tabela] = destino.gravar(conn, f"sheets:{fonte['nome']}", lote, sync_id)
    conn.close()
    if erros and not resultado:
        raise RuntimeError(f"{fonte['nome']}: " + "; ".join(erros))
    return {"fonte": fonte["nome"], "tabelas": resultado, "avisos": erros}


def rodar_flowup() -> dict:
    from . import mysql

    cfg = config()["flowup"]
    conn = destino.conectar()
    destino.preparar_controle(conn)
    sync_id = destino.novo_sync_id(conn)
    conn.commit()
    my = mysql.conectar()
    resultado = {}
    try:
        for t in cfg["tabelas"]:
            lote = mysql.lote_da_tabela(my, t, cfg.get("schema", "raw_flowup"), cfg.get("prefixo", "fct_"),
                                        (cfg.get("colunas") or {}).get(t))
            resultado[lote.tabela] = destino.gravar(conn, "flowup", lote, sync_id)
    finally:
        my.close()
        conn.close()
    return resultado


def rodar_odata() -> dict:
    from . import odata

    resultado = {}
    conn = destino.conectar()
    destino.preparar_controle(conn)
    sync_id = destino.novo_sync_id(conn)
    conn.commit()
    for f in config().get("odata", []):
        url = os.environ.get(f.get("url_env", "AGILIZA_ODATA_URL"))
        lote = odata.lote_da_entidade(f["schema"], f["tabela"], url=url, expand=f.get("expand"), colunas=f.get("colunas"))
        resultado[f["tabela"]] = destino.gravar(conn, f"odata:{f['nome']}", lote, sync_id)
    conn.close()
    return resultado


def fontes_genericas(somente_ativas: bool = True) -> list[dict]:
    """Seção `fontes:` (MySQL, OData, API JSON, CSV por URL), cadastradas pela tela ou pelo MCP."""
    return [f for f in config().get("fontes", []) or [] if f.get("ativo", True) or not somente_ativas]


def rodar_generica(fonte: dict) -> dict:
    from . import genericos

    lotes = genericos.lotes(fonte)
    conn = destino.conectar()
    destino.preparar_controle(conn)
    sync_id = destino.novo_sync_id(conn)
    conn.commit()
    resultado = {}
    try:
        for lote in lotes:
            resultado[lote.tabela] = destino.gravar(conn, f"{fonte['tipo']}:{fonte['nome']}", lote, sync_id)
    finally:
        conn.close()
    return {"fonte": fonte["nome"], "tabelas": resultado, "avisos": []}


if __name__ == "__main__":
    alvo = sys.argv[1] if len(sys.argv) > 1 else "sheets"
    if alvo == "sheets":
        nomes = set(sys.argv[2:])
        for f in fontes_sheets():
            if not nomes or f["nome"] in nomes:
                print(rodar_planilha(f))
    elif alvo == "flowup":
        print(rodar_flowup())
    elif alvo == "odata":
        print(rodar_odata())
    elif alvo == "fontes":
        nomes = set(sys.argv[2:])
        for f in fontes_genericas():
            if not nomes or f["nome"] in nomes:
                print(rodar_generica(f))
