"""Escrita no DW no formato que o Airbyte deixava (destination-postgres v2, full refresh overwrite).

Contrato (migracao-cloud/mapa-fontes-e-modelos.md, seção 1):
- mesmo schema, tabela e colunas, com a caixa preservada;
- colunas técnicas _airbyte_raw_id, _airbyte_extracted_at, _airbyte_meta (jsonb), _airbyte_generation_id;
- overwrite: a tabela passa a ter só as linhas desta extração.

Diferença deliberada: em vez de DROP + CREATE, a tabela que já existe é preservada (TRUNCATE + INSERT
numa transação). A ordem das colunas não muda (o Power BI "Alocação Individual" lê por posição),
view dependente não cai e quem lê nunca vê a tabela vazia. Coluna nova entra no fim, como o
propagate_columns do Airbyte; coluna que sumiu da fonte fica, com NULL.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

import psycopg
from psycopg import sql

COLUNAS_AIRBYTE = [
    ("_airbyte_raw_id", "varchar"),
    ("_airbyte_extracted_at", "timestamp with time zone"),
    ("_airbyte_meta", "jsonb"),
    ("_airbyte_generation_id", "bigint"),
]
SCHEMA_CONTROLE = "claudebyte"


def nome_airbyte(texto: str) -> str:
    """Nome de tabela/coluna como o destination-postgres do Airbyte gravava.

    NFKD (º vira o), tira acento, troca cada caractere fora de [A-Za-z0-9_] por "_",
    sem colapsar nem aparar. "Nº EAP" -> "No_EAP"; "% CONCLUÍDA" -> "__CONCLUIDA".
    Conferido em 23/12/2026 contra as 11.776 colunas de catálogo de produção (todas batem):
    espaços em volta de uma quebra de linha viram um espaço só ("Data de \nConclusão" ->
    "Data_de_Conclusao") e nome que começa com dígito ganha "_" ("16/11/2026" -> "_16_11_2026").
    """
    t = re.sub(r"[ \t]*\n[ \t]*", " ", texto)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Za-z0-9_]", "_", t)
    if t[:1].isdigit():
        t = "_" + t
    return t[:63]


def dsn() -> str:
    return os.environ["DW_PG_DSN"]


@dataclass
class Lote:
    """Uma tabela a gravar: colunas na ordem da fonte e as linhas (listas, alinhadas às colunas)."""

    schema: str
    tabela: str
    colunas: list[str]
    tipos: dict[str, str] = field(default_factory=dict)  # coluna -> tipo postgres (padrão: varchar)
    linhas: list[Sequence[Any]] = field(default_factory=list)


def _colunas_existentes(cur, schema: str, tabela: str) -> list[tuple[str, str]]:
    cur.execute(
        """select column_name, data_type from information_schema.columns
           where table_schema = %s and table_name = %s order by ordinal_position""",
        (schema, tabela),
    )
    return [(r[0], r[1]) for r in cur.fetchall()]


def _registrar(cur, fonte: str, lote: Lote, sync_id: int, inicio: datetime, status: str, erro: str | None):
    cur.execute(
        sql.SQL(
            """insert into {}.execucoes (sync_id, fonte, schema_destino, tabela, linhas, colunas, inicio, fim, status, erro)
               values (%s,%s,%s,%s,%s,%s,%s,now(),%s,%s)"""
        ).format(sql.Identifier(SCHEMA_CONTROLE)),
        (sync_id, fonte, lote.schema, lote.tabela, len(lote.linhas), len(lote.colunas), inicio, status, erro),
    )


def preparar_controle(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(sql.SQL("create schema if not exists {}").format(sql.Identifier(SCHEMA_CONTROLE)))
        cur.execute(
            sql.SQL(
                """create table if not exists {}.execucoes (
                     id bigserial primary key, sync_id bigint, fonte text, schema_destino text, tabela text,
                     linhas integer, colunas integer, inicio timestamptz, fim timestamptz, status text, erro text)"""
            ).format(sql.Identifier(SCHEMA_CONTROLE))
        )
        cur.execute(sql.SQL("create sequence if not exists {}.sync_id").format(sql.Identifier(SCHEMA_CONTROLE)))
    conn.commit()


def novo_sync_id(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(sql.SQL("select nextval({})").format(sql.Literal(f"{SCHEMA_CONTROLE}.sync_id")))
        return int(cur.fetchone()[0])


def gravar(conn, fonte: str, lote: Lote, sync_id: int) -> int:
    """Grava o lote em overwrite, preservando a tabela existente. Devolve o número de linhas."""
    inicio = datetime.now(timezone.utc)
    ident = sql.Identifier(lote.schema, lote.tabela)
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(sql.SQL("create schema if not exists {}").format(sql.Identifier(lote.schema)))
                existentes = _colunas_existentes(cur, lote.schema, lote.tabela)
                if not existentes:
                    defs = [sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL(t)) for c, t in COLUNAS_AIRBYTE]
                    defs += [
                        sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL(lote.tipos.get(c, "varchar")))
                        for c in lote.colunas
                    ]
                    cur.execute(sql.SQL("create table {} ({})").format(ident, sql.SQL(", ").join(defs)))
                    existentes = _colunas_existentes(cur, lote.schema, lote.tabela)
                else:
                    nomes = {c for c, _ in existentes}
                    for c, t in COLUNAS_AIRBYTE:
                        if c not in nomes:
                            cur.execute(sql.SQL("alter table {} add column {} {}").format(ident, sql.Identifier(c), sql.SQL(t)))
                    for c in lote.colunas:
                        if c not in nomes:
                            cur.execute(
                                sql.SQL("alter table {} add column {} {}").format(
                                    ident, sql.Identifier(c), sql.SQL(lote.tipos.get(c, "varchar"))
                                )
                            )
                    existentes = _colunas_existentes(cur, lote.schema, lote.tabela)

                cur.execute(sql.SQL("truncate table {}").format(ident))
                alvo = [c for c, _ in COLUNAS_AIRBYTE] + list(lote.colunas)
                agora = datetime.now(timezone.utc)
                meta = json.dumps({"sync_id": sync_id, "changes": []})
                copy_sql = sql.SQL("copy {} ({}) from stdin").format(
                    ident, sql.SQL(", ").join(sql.Identifier(c) for c in alvo)
                )
                with cur.copy(copy_sql) as cp:
                    for linha in lote.linhas:
                        cp.write_row([str(uuid.uuid4()), agora, meta, 0, *linha])
            with conn.cursor() as cur:
                _registrar(cur, fonte, lote, sync_id, inicio, "ok", None)
        return len(lote.linhas)
    except Exception as e:  # registra e propaga: a task do Airflow falha e tenta de novo
        conn.rollback()
        with conn.cursor() as cur:
            _registrar(cur, fonte, lote, sync_id, inicio, "falha", repr(e)[:2000])
        conn.commit()
        raise


def conectar():
    return psycopg.connect(dsn(), autocommit=False)
