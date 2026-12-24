"""Claude-Metadata: o catálogo do Meka DW no lugar do OpenMetadata.

Fonte: catalogo/tabelas/<schema>/<tabela>.yml (versionado) e linhagem.yml.
Faz duas coisas, idempotentes, ao fim de cada ciclo do pipeline (os marts são recriados a cada
passada e perdem o COMMENT ON):
1. aplica COMMENT ON TABLE / COLUMN no DW para tudo que existe no catálogo;
2. gera catalogo.json e a página estática (index.html) com tabelas, colunas, tipos, contagens,
   linhagem e o que existe no banco sem descrição.

    python3 claudemetadata.py [--sem-comentarios] [--saida /srv/catalogo]
"""
from __future__ import annotations

import argparse
import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import yaml
from psycopg import sql

BASE = Path(__file__).resolve().parent
SCHEMAS_VISIVEIS = r"^(raw_|stg_|int_|mart_|public$)"


def carregar_catalogo() -> dict[tuple[str, str], dict]:
    out = {}
    for p in sorted((BASE / "tabelas").glob("*/*.yml")):
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        out[(d["schema"], d["tabela"])] = d
    return out


def descricao_coluna(doc: dict, coluna: str) -> str | None:
    if coluna in doc.get("colunas", {}):
        return doc["colunas"][coluna]
    for r in doc.get("regras_colunas", []):
        if coluna.startswith(r["prefixo"]):
            return r["descricao"]
    return None


def inventario(cur) -> dict[tuple[str, str], dict]:
    cur.execute(
        """select c.table_schema, c.table_name, c.column_name, c.data_type, c.ordinal_position
           from information_schema.columns c join information_schema.tables t
             on t.table_schema = c.table_schema and t.table_name = c.table_name and t.table_type = 'BASE TABLE'
           where c.table_schema ~ %s and c.table_name !~ '[0-9a-f]{32}$'
           order by 1, 2, 5""",
        (SCHEMAS_VISIVEIS,),
    )
    inv: dict[tuple[str, str], dict] = {}
    for s, t, c, tipo, _ in cur.fetchall():
        inv.setdefault((s, t), {"colunas": []})["colunas"].append({"nome": c, "tipo": tipo})
    cur.execute(
        """select n.nspname, c.relname, c.reltuples::bigint, pg_total_relation_size(c.oid)
           from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where c.relkind = 'r' and n.nspname ~ %s""",
        (SCHEMAS_VISIVEIS,),
    )
    for s, t, linhas, bytes_ in cur.fetchall():
        if (s, t) in inv:
            inv[(s, t)].update(linhas_estimadas=max(int(linhas), 0), bytes=int(bytes_))
    return inv


def aplicar_comentarios(conn, cat, inv) -> tuple[int, int]:
    nt = nc = 0
    with conn.cursor() as cur:
        for (s, t), doc in cat.items():
            if (s, t) not in inv:
                continue
            cur.execute(sql.SQL("comment on table {} is {}").format(sql.Identifier(s, t), sql.Literal(doc.get("descricao") or None)))
            nt += 1
            for col in inv[(s, t)]["colunas"]:
                d = descricao_coluna(doc, col["nome"])
                if d:
                    cur.execute(
                        sql.SQL("comment on column {}.{} is {}").format(
                            sql.Identifier(s, t), sql.Identifier(col["nome"]), sql.Literal(d)
                        )
                    )
                    nc += 1
    conn.commit()
    return nt, nc


def linhagem() -> list[dict]:
    p = BASE / "linhagem.yml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else []


def gerar_pagina(cat, inv, saida: Path) -> None:
    saida.mkdir(parents=True, exist_ok=True)
    agora = datetime.now(ZoneInfo("America/Recife")).strftime("%d/%m/%Y %H:%M")
    tabelas = []
    for (s, t), info in sorted(inv.items()):
        doc = cat.get((s, t), {})
        tabelas.append({
            "schema": s, "tabela": t, "descricao": doc.get("descricao"), "tier": doc.get("tier"),
            "fonte": doc.get("fonte"), "dono": doc.get("dono"), "linhas_estimadas": info.get("linhas_estimadas"),
            "bytes": info.get("bytes"),
            "colunas": [{**c, "descricao": descricao_coluna(doc, c["nome"]) if doc else None} for c in info["colunas"]],
        })
    # documentadas que não existem no banco também aparecem (marcadas)
    for (s, t), doc in cat.items():
        if (s, t) not in inv:
            tabelas.append({"schema": s, "tabela": t, "descricao": doc.get("descricao"), "tier": doc.get("tier"),
                            "fonte": doc.get("fonte"), "ausente_no_banco": True,
                            "colunas": [{"nome": k, "descricao": v} for k, v in doc.get("colunas", {}).items()]})
    dados = {"gerado_em": agora, "tabelas": tabelas, "linhagem": linhagem()}
    (saida / "catalogo.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    modelo = (BASE / "pagina.html").read_text(encoding="utf-8")
    (saida / "index.html").write_text(modelo.replace("/*DADOS*/null", json.dumps(dados, ensure_ascii=False)), encoding="utf-8")
    for icone in ("claudemetadata.svg", "claudebyte.svg", "favicon-claudemetadata.ico"):
        origem = BASE.parent / "icones" / icone
        if origem.exists():
            (saida / icone).write_bytes(origem.read_bytes())
    for f in saida.iterdir():
        f.chmod(0o644)


def conceder_leitura(conn) -> None:
    """O papel dw_leitura (Power BI, Planilha de Gestão, MCP) lê todo schema, inclusive os que o dbt criar
    depois; as tabelas novas já vêm pelo ALTER DEFAULT PRIVILEGES. Ficam de fora o controle do Claude-byte
    (claudebyte), a governança de acesso e o OAuth do MCP (governanca) e os schemas de teste das propostas dbt
    (prop_<id>). Sem o papel, não faz nada."""
    with conn.cursor() as cur:
        cur.execute("select 1 from pg_roles where rolname = 'dw_leitura'")
        if not cur.fetchone():
            return
        cur.execute(
            """do $$ declare s text; begin
                 for s in select nspname from pg_namespace where nspname !~ '^(pg_|information_schema|claudebyte|governanca$|prop_[0-9]+$)' loop
                   execute format('grant usage on schema %I to dw_leitura', s);
                   execute format('grant select on all tables in schema %I to dw_leitura', s);
                 end loop; end $$"""
        )
    conn.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sem-comentarios", action="store_true")
    ap.add_argument("--saida", default=os.environ.get("CATALOGO_SAIDA", "/opt/airflow/catalogo-site"))
    a = ap.parse_args()
    cat = carregar_catalogo()
    with psycopg.connect(os.environ["DW_PG_DSN"]) as conn:
        with conn.cursor() as cur:
            inv = inventario(cur)
        if not a.sem_comentarios:
            nt, nc = aplicar_comentarios(conn, cat, inv)
            print(f"comentários: {nt} tabelas, {nc} colunas")
        conceder_leitura(conn)
    gerar_pagina(cat, inv, Path(a.saida))
    print(f"página: {len(inv)} tabelas no banco, {len(cat)} documentadas, em {a.saida}")


if __name__ == "__main__":
    main()
