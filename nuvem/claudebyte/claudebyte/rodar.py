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
    pedidas = [a if isinstance(a, str) else a["aba"] for a in fonte["abas"]]
    existentes, dados = sheets.ler_planilha(fonte["spreadsheet_id"], pedidas)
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


def _hash_fonte(fonte: dict) -> str:
    import hashlib
    import json

    return hashlib.sha256(json.dumps(fonte, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _estado_sheets(conn) -> dict[str, tuple]:
    from psycopg import sql

    with conn.cursor() as cur:
        cur.execute(sql.SQL(
            """create table if not exists {}.sheets_estado (
                 fonte text primary key, spreadsheet_id text, modificado_em timestamptz, config_hash text,
                 lido_em timestamptz)""").format(sql.Identifier(destino.SCHEMA_CONTROLE)))
        cur.execute(sql.SQL("select fonte, modificado_em, config_hash from {}.sheets_estado").format(
            sql.Identifier(destino.SCHEMA_CONTROLE)))
        out = {f: (m, h) for f, m, h in cur.fetchall()}
    conn.commit()
    return out


def rodar_sheets(completa: bool = False, paralelas: int = 6) -> dict:
    """Todas as planilhas numa execução só, lendo apenas as que mudaram desde a última leitura.

    Uma chamada ao Drive diz a última edição de cada planilha; lê-se a planilha editada depois da última
    leitura, a que nunca foi lida, a que o Drive não mostrou e a que teve a entrada do fontes.yaml alterada
    (aba ou coluna nova). `completa` lê todas: a DAG faz isso a cada 6 h, por causa das fórmulas voláteis.
    As leituras correm em paralelo no ritmo da cota (sheets.cota). Erro numa planilha não para as outras;
    no fim, levanta a lista dos erros para a DAG falhar e tentar de novo só essas.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from datetime import datetime, timezone

    from psycopg import sql

    from . import sheets

    t0 = time.time()
    conn = destino.conectar()
    destino.preparar_controle(conn)
    estado = _estado_sheets(conn)
    avisos = []
    try:
        mods = {} if completa else sheets.modificadas()
    except Exception as e:  # sem o Drive, lê tudo: mais lento, nunca errado
        mods, completa = {}, True
        avisos.append(f"Drive indisponível, leitura completa: {str(e)[:200]}")
    alvo, puladas = [], 0
    for f in fontes_sheets():
        h, ant = _hash_fonte(f), estado.get(f["nome"])
        m = mods.get(f["spreadsheet_id"])
        if completa or not ant or not m or ant[1] != h or ant[0] is None or datetime.fromisoformat(m.replace("Z", "+00:00")) > ant[0]:
            alvo.append((f, h, m))
        else:
            puladas += 1
    lidas, erros = {}, {}
    with ThreadPoolExecutor(max_workers=paralelas) as ex:
        futs = {ex.submit(rodar_planilha, f): (f, h, m) for f, h, m in alvo}
        for fut in as_completed(futs):
            f, h, m = futs[fut]
            try:
                r = fut.result()
            except Exception as e:
                erros[f["nome"]] = str(e)[:300]
                continue
            lidas[f["nome"]] = sum(r["tabelas"].values())
            if r.get("avisos"):
                avisos.append(f"{f['nome']}: " + "; ".join(r["avisos"]))
            with conn.cursor() as cur:
                cur.execute(sql.SQL(
                    """insert into {}.sheets_estado (fonte, spreadsheet_id, modificado_em, config_hash, lido_em)
                       values (%s,%s,%s,%s,now()) on conflict (fonte) do update set spreadsheet_id=excluded.spreadsheet_id,
                       modificado_em=excluded.modificado_em, config_hash=excluded.config_hash, lido_em=now()""").format(
                    sql.Identifier(destino.SCHEMA_CONTROLE)),
                    (f["nome"], f["spreadsheet_id"], m or datetime.now(timezone.utc).isoformat(), h))
            conn.commit()
    conn.close()
    resumo = {"completa": completa, "lidas": len(lidas), "puladas_sem_mudanca": puladas, "erros": erros,
              "avisos": avisos, "segundos": round(time.time() - t0, 1), "linhas": lidas}
    print(f"claudebyte sheets: {len(lidas)} lidas, {puladas} sem mudança, {len(erros)} com erro, {resumo['segundos']} s")
    if erros:
        raise RuntimeError(f"{len(erros)} planilha(s) com erro: " + "; ".join(f"{k}: {v}" for k, v in erros.items()))
    return resumo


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
    if alvo == "sheets-todas":
        print(rodar_sheets(completa="--completa" in sys.argv))
    elif alvo == "sheets":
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
