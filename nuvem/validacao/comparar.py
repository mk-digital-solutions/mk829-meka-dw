"""Compara o DW da nuvem com a foto de produção restaurada do recon, tabela a tabela.

    python3 comparar.py --schemas public,raw_cronogramas,raw_flowup [--saida relatorio.json]

Dois bancos no mesmo dw-db: `postgres` (o DW da nuvem, que o Claude-byte e o dbt atualizam) e
`producao_recon` (o dump de produção do recon, intocado). Para cada tabela que existe na produção:

- colunas: mesmos nomes, mesma ordem, mesmos tipos (o que o Power BI e o dbt enxergam);
- linhas: contagem nos dois lados;
- conteúdo: hash de cada linha sem as colunas _airbyte_* (que mudam a cada carga), comparado como
  multiconjunto: quantas linhas da produção existem idênticas na nuvem e vice-versa;
- frescor: última carga de cada lado (_airbyte_extracted_at), para separar "diferente porque a
  planilha mudou depois do recon" de "diferente porque o extrator errou".

Saída: uma linha por tabela no terminal e o JSON completo em --saida.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime

import psycopg
from psycopg import sql

NUVEM = os.environ.get("DW_PG_DSN", "postgresql://admin@dw-db:5432/postgres")
IGNORAR = None  # regex de colunas que mudam a cada execução (ex.: carimbo de hora do dbt), via --ignorar
PROD = os.environ.get("PROD_PG_DSN", NUVEM.rsplit("/", 1)[0] + "/producao_recon")


def tabelas(conn, schemas: list[str]) -> list[tuple[str, str]]:
    return conn.execute(
        """select table_schema, table_name from information_schema.tables
           where table_schema = any(%s) and table_type = 'BASE TABLE'
             and table_name !~ '[0-9a-f]{32}$' order by 1, 2""",
        (schemas,),
    ).fetchall()


def colunas(conn, schema: str, tabela: str) -> list[tuple[str, str]]:
    return conn.execute(
        """select column_name, data_type from information_schema.columns
           where table_schema = %s and table_name = %s order by ordinal_position""",
        (schema, tabela),
    ).fetchall()


def resumo(conn, schema: str, tabela: str, cols: list[str]) -> tuple[int, dict, str | None]:
    """(linhas, {hash: quantidade}, última carga)."""
    dados = [c for c in cols if not c.startswith("_airbyte_") and not (IGNORAR and IGNORAR.search(c))]
    t = sql.Identifier(schema, tabela)
    linha = sql.SQL("md5(row({})::text)").format(sql.SQL(", ").join(sql.Identifier(c) for c in dados)) if dados \
        else sql.SQL("''")
    hashes: dict[str, int] = {}
    for h, n in conn.execute(sql.SQL("select {}, count(*) from {} group by 1").format(linha, t)):
        hashes[h] = n
    ultima = None
    if "_airbyte_extracted_at" in cols:
        v = conn.execute(sql.SQL("select max(_airbyte_extracted_at) from {}").format(t)).fetchone()[0]
        ultima = (v.isoformat() if hasattr(v, "isoformat") else str(v)) if v else None
    return sum(hashes.values()), hashes, ultima


def comparar(schemas: list[str]) -> list[dict]:
    out = []
    with psycopg.connect(PROD) as p, psycopg.connect(NUVEM) as n:
        nuvem_existentes = set(tabelas(n, schemas))
        for schema, tabela in tabelas(p, schemas):
            r = {"tabela": f"{schema}.{tabela}"}
            cp = colunas(p, schema, tabela)
            if (schema, tabela) not in nuvem_existentes:
                r.update(estado="ausente_na_nuvem")
                out.append(r)
                continue
            cn = colunas(n, schema, tabela)
            r["colunas_iguais"] = cp == cn
            if not r["colunas_iguais"]:
                r["colunas_so_prod"] = [c for c in cp if c not in cn]
                r["colunas_so_nuvem"] = [c for c in cn if c not in cp]
            comuns = [c for c, _ in cp if c in {x for x, _ in cn}]
            lp, hp, up = resumo(p, schema, tabela, comuns)
            ln, hn, un = resumo(n, schema, tabela, comuns)
            iguais = sum(min(q, hn.get(h, 0)) for h, q in hp.items())
            r.update(linhas_prod=lp, linhas_nuvem=ln, linhas_identicas=iguais, carga_prod=up, carga_nuvem=un)
            if r["colunas_iguais"] and lp == ln == iguais:
                r["estado"] = "identica"
            elif r["colunas_iguais"]:
                r["estado"] = "conteudo_difere"
            else:
                r["estado"] = "estrutura_difere"
            out.append(r)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--schemas", default="public,raw_cronogramas,raw_flowup")
    ap.add_argument("--saida")
    ap.add_argument("--ignorar", help="regex de colunas fora do hash, como carimbo de hora da execução")
    a = ap.parse_args()
    if a.ignorar:
        import re
        global IGNORAR
        IGNORAR = re.compile(a.ignorar, re.I)
    res = comparar(a.schemas.split(","))
    for r in res:
        extra = "" if r["estado"] in ("identica", "ausente_na_nuvem") else \
            f" prod={r.get('linhas_prod')} nuvem={r.get('linhas_nuvem')} iguais={r.get('linhas_identicas')}" \
            f" carga_prod={str(r.get('carga_prod'))[:16]}"
        print(f"{r['estado']:18} {r['tabela']}{extra}")
    from collections import Counter
    print(dict(Counter(r["estado"] for r in res)))
    if a.saida:
        json.dump({"gerado_em": datetime.now().isoformat(), "tabelas": res}, open(a.saida, "w"), indent=1,
                  ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
