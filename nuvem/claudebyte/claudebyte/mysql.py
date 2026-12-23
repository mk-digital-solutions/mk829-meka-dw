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
        ssl=None if "ssl=0" in (u.query or "") else {"ssl": {}},  # Azure MySQL exige TLS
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
    if isinstance(v, Decimal):
        # o Airbyte passa o número por JSON: 0.00 vira 0, 1500.50 vira 1500.5 (conferido em 23/12/2026)
        return format(v.normalize(), "f")
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)  # double também passa por JSON: 3.0 vira 3
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, str) and v == "":
        return None  # texto vazio chega NULL em produção; só espaços fica como está
    return v


def lote_da_tabela(conn, tabela_mysql: str, schema: str = "raw_flowup", prefixo: str = "fct_",
                   catalogo: list[str] | None = None) -> Lote:
    """Lê a tabela inteira. Com `catalogo` (campos escolhidos na conexão do Airbyte), só essas colunas:
    a conexão de produção deixava de fora senha, salt e token do membro, por exemplo."""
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
    if catalogo:
        permitidas = set(catalogo)
        nomes = [n for n in nomes if n in permitidas]
    tipos = {c[0]: _tipo_pg(c[1], c[2]) for c in cols}
    linhas = []
    with conn.cursor() as cur:
        cur.execute("select " + ", ".join(f"`{n}`" for n in nomes) + f" from `{tabela_mysql}`")
        for r in cur:
            linhas.append([_valor(v) for v in r])
    return Lote(schema=schema, tabela=prefixo + tabela_mysql.lower(), colunas=nomes, tipos=tipos, linhas=linhas)
