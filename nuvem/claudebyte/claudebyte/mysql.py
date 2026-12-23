"""Extrator do Flowup (MySQL/MariaDB) no lugar do source-mysql do Airbyte.

Tabela de destino: raw_flowup.fct_<tabela em minúsculo>, colunas com o mesmo nome do MySQL.
O tipo importa (flowup_mart decide pelo data_type): a tabela restaurada do on-prem já traz os
tipos que o Airbyte criou; para tabela nova, o mapa abaixo segue o que o destination-postgres fazia.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import unquote, urlparse

import pymysql

from .destino import Lote

MAPA_TIPOS = {
    "tinyint": "bigint", "smallint": "bigint", "mediumint": "bigint", "int": "bigint", "bigint": "bigint",
    "decimal": "numeric", "float": "numeric", "double": "numeric",
    "bit": "boolean", "bool": "boolean", "boolean": "boolean",
    "date": "date", "datetime": "timestamp without time zone", "timestamp": "timestamp with time zone",
    "time": "time without time zone", "year": "bigint", "json": "jsonb",
}


def conectar(url: str | None = None):
    u = urlparse(url or os.environ["FLOWUP_MYSQL_URL"])
    return pymysql.connect(
        host=u.hostname, port=u.port or 3306, user=unquote(u.username or ""), password=unquote(u.password or ""),
        database=u.path.lstrip("/"), charset="utf8mb4", cursorclass=pymysql.cursors.SSCursor, read_timeout=600,
        ssl={"ssl": {}} if "ssl=1" in (u.query or "") else None,
    )


def _tipo_pg(data_type: str, column_type: str) -> str:
    if data_type == "tinyint" and column_type.startswith("tinyint(1)"):
        return "boolean"
    return MAPA_TIPOS.get(data_type, "varchar")


def _valor(v):
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        return v.decode("utf-8", "replace") if len(v) != 1 else str(bool(v[0])).lower()
    if isinstance(v, timedelta):
        s = int(v.total_seconds())
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    if isinstance(v, (datetime, date, Decimal)):
        return v.isoformat() if not isinstance(v, Decimal) else str(v)
    return v


def lote_da_tabela(conn, tabela_mysql: str, schema: str = "raw_flowup", prefixo: str = "fct_") -> Lote:
    with conn.cursor() as cur:
        cur.execute(
            """select column_name, data_type, column_type from information_schema.columns
               where table_schema = database() and table_name = %s order by ordinal_position""",
            (tabela_mysql,),
        )
        cols = cur.fetchall()
    if not cols:
        raise ValueError(f"tabela {tabela_mysql} não existe no Flowup")
    nomes = [c[0] for c in cols]
    tipos = {c[0]: _tipo_pg(c[1], c[2]) for c in cols}
    linhas = []
    with conn.cursor() as cur:
        cur.execute("select " + ", ".join(f"`{n}`" for n in nomes) + f" from `{tabela_mysql}`")
        for r in cur:
            linhas.append([_valor(v) for v in r])
    return Lote(schema=schema, tabela=prefixo + tabela_mysql.lower(), colunas=nomes, tipos=tipos, linhas=linhas)
