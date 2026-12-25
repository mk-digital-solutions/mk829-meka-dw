"""Claude-Metadata: o catálogo do Meka DW no lugar do OpenMetadata.

Fonte: catalogo/tabelas/<schema>/<tabela>.yml (versionado) e linhagem.yml.
Faz duas coisas, idempotentes, ao fim de cada ciclo do pipeline (os marts são recriados a cada
passada e perdem o COMMENT ON):
1. aplica COMMENT ON TABLE / COLUMN no DW para tudo que existe no catálogo;
2. gera catalogo.json e a página estática (index.html) com tabelas, colunas, tipos, contagens,
   linhagem e o que existe no banco sem descrição;
3. gera linhagem.json: a linhagem de tabela e de coluna, da fonte do Claude-byte até a Planilha de Gestão e o
   Power BI (linhagem.py), compilando os modelos dbt num diretório temporário.

    python3 claudemetadata.py [--sem-comentarios] [--saida /srv/catalogo]
"""
from __future__ import annotations

import argparse
import ast
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlparse
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import yaml
from psycopg import sql

BASE = Path(__file__).resolve().parent
SCHEMAS_VISIVEIS = r"^(raw_|stg_|int_|mart_|public$)"
VENDOR = BASE / "_vendor"          # sqlglot, quando a imagem ainda não o traz (fora do git)
SQLGLOT = "sqlglot==26.33.0"
DBT_PROJETO = Path(os.environ.get("DBT_PROJETO", "/opt/airflow/dags/dbt/meka-dw"))
DBT_BIN = os.environ.get("DBT_BIN", "/home/airflow/.local/bin/dbt")
DAG_GESTAO = Path(os.environ.get("DAG_GESTAO", "/opt/airflow/dags/sheets_planilha_gestao.py"))
FONTES_YAML = Path(os.environ.get("CLAUDEBYTE_CONFIG", "/opt/airflow/claudebyte/fontes.yaml"))
# Modelos que copiam um schema inteiro com DROP/CREATE no Jinja: não se compilam (a compilação executaria o DDL);
# a regra deles (mesma tabela, mesma coluna) vale sobre o banco. Schemas conforme os vars das DAGs dbt_*.
COPIAS = [
    {"modelo": "planilhas_raw", "de": "public", "para": "raw_planilhas", "tipo": "direta", "excluir": r"[0-9a-f]{32}$"},
    {"modelo": "planilhas_stg", "de": "raw_planilhas", "para": "stg_planilhas", "tipo": "transformada", "excluir": r"_BANCO_BI$"},
    {"modelo": "planilhas_mart", "de": "stg_planilhas", "para": "mart_planilhas", "tipo": "direta"},
    {"modelo": "flowup_mart", "de": "raw_flowup", "para": "mart_flowup", "tipo": "direta"},
    {"modelo": "mmgp_mart", "de": "raw_mmgp", "para": "mart_mmgp", "tipo": "direta"},
]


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


# ======================================================================== linhagem
def _garantir_sqlglot() -> None:
    if VENDOR.exists():
        sys.path.insert(0, str(VENDOR))
    try:
        import sqlglot  # noqa: F401
    except ImportError:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--target", str(VENDOR), SQLGLOT],
                           capture_output=True, text=True, timeout=300)
        print("sqlglot instalado em _vendor" if r.returncode == 0 else f"sqlglot não instalou: {r.stderr[-300:]}")
        sys.path.insert(0, str(VENDOR))


def _modelos_com_ddl() -> list[str]:
    # por caminho, nunca pelo nome nu: "planilhas_stg" casaria também a pasta e tiraria o fct_banco_bi
    return sorted(f"path:{p.relative_to(DBT_PROJETO)}" for p in (DBT_PROJETO / "models").rglob("*.sql")
                  if re.search(r"(?i)\b(create|drop)\s+table\b", p.read_text(encoding="utf-8", errors="ignore")))


def compilar_dbt(conn) -> tuple[list[dict], list[str]]:
    """dbt compile num diretório temporário (perfil montado do DW_PG_DSN e apagado no fim). Devolve os modelos
    compilados (nome, relação, caminho, SQL) e os avisos."""
    with conn.cursor() as cur:
        cur.execute("""select distinct lower(substring(tablename from '(?i)mk[0-9]+')) from pg_tables
                       where schemaname = 'raw_cronogramas' and tablename ~* '^mk[0-9]+_00___' order by 1""")
        cronogramas = [r[0] for r in cur.fetchall()]
    d = urlparse(os.environ["DW_PG_DSN"])
    tmp = Path(tempfile.mkdtemp(prefix="linhagem-dbt-"))
    try:
        perfil = {"meka_dw_postgres": {"target": "dev", "outputs": {"dev": {
            "type": "postgres", "host": d.hostname, "port": d.port or 5432, "user": unquote(d.username or ""),
            "password": unquote(d.password or ""), "dbname": (d.path or "/postgres").lstrip("/"), "schema": "mart", "threads": 4}}}}
        (tmp / "profiles.yml").write_text(yaml.safe_dump(perfil), encoding="utf-8")
        (tmp / "profiles.yml").chmod(0o600)
        ddl = _modelos_com_ddl()
        cmd = [DBT_BIN, "compile", "--project-dir", str(DBT_PROJETO), "--profiles-dir", str(tmp),
               "--target-path", str(tmp / "target"), "--log-path", str(tmp / "logs"), "--no-partial-parse", "--quiet",
               "--vars", json.dumps({"cronogramas": cronogramas})]
        if ddl:
            cmd += ["--exclude", *ddl]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, cwd=tmp)
        avisos = ([f"modelos com DDL fora da compilação (linhagem pela regra): "
                   f"{', '.join(Path(x).stem for x in ddl)}"] if ddl else [])
        man = tmp / "target" / "manifest.json"
        if r.returncode or not man.exists():
            avisos.append(f"dbt compile falhou (código {r.returncode}): {(r.stdout + r.stderr)[-400:]}")
            if not man.exists():
                return [], avisos
        nos = json.loads(man.read_text(encoding="utf-8"))["nodes"].values()
        modelos = [{"modelo": n["name"], "relacao": f"{n['schema']}.{n['alias']}", "caminho": n.get("original_file_path"),
                    "sql": n["compiled_code"]} for n in nos if n.get("resource_type") == "model" and n.get("compiled_code")]
        return modelos, avisos
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def consumidores() -> dict:
    """Planilha de Gestão lida da DAG (ABAS, MAPA_MANUAL, planilha padrão) + o que consumidores.yml declara."""
    out = yaml.safe_load((BASE / "consumidores.yml").read_text(encoding="utf-8")) or {}
    if DAG_GESTAO.exists():
        vals = {}
        for n in ast.parse(DAG_GESTAO.read_text(encoding="utf-8")).body:
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in (
                    "ABAS", "MAPA_MANUAL", "SPREADSHEET_ID_PADRAO"):
                vals[n.targets[0].id] = ast.literal_eval(n.value)
        out["planilha_gestao"] = {
            "spreadsheet_id": vals.get("SPREADSHEET_ID_PADRAO"), "dag": "sheets_planilha_gestao",
            "abas": {k: list(v) for k, v in (vals.get("ABAS") or {}).items()}, "mapa_manual": vals.get("MAPA_MANUAL") or {},
            "nota": "a DAG só grava com a Variable nuvem_escreve_planilha_gestao (corte)"}
    return out


POWERBI_MODELO = Path(os.environ.get("POWERBI_MODELO", str(BASE / "_dados/powerbi_modelo.json")))   # scanner.py na tauren
GOOGLE_SA = Path(os.environ.get("GOOGLE_SA", "/opt/airflow/segredos/google-sa.json"))


def _abas_por_gid(planilhas: set[str], cache_arq: Path) -> dict:
    """{planilha: {gid: aba}} pela API do Sheets (conta de serviço), com cache; planilha sem acesso fica de fora."""
    cache = json.loads(cache_arq.read_text(encoding="utf-8")) if cache_arq.exists() else {}
    faltam = [p for p in planilhas if p not in cache]
    if faltam and GOOGLE_SA.exists():
        try:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            cr = service_account.Credentials.from_service_account_file(
                str(GOOGLE_SA), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
            sv = build("sheets", "v4", credentials=cr, cache_discovery=False)
            for pid in faltam:
                try:
                    d = sv.spreadsheets().get(spreadsheetId=pid, fields="properties.title,sheets.properties(sheetId,title)").execute()
                    cache[pid] = {"titulo": d["properties"]["title"],
                                  "abas": {str(s["properties"]["sheetId"]): s["properties"]["title"] for s in d["sheets"]}}
                except Exception as e:  # noqa: BLE001 - sem acesso: o gid fica como está
                    cache[pid] = {"erro": type(e).__name__}
            cache_arq.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except ImportError:
            pass
    return cache


def powerbi_modelo(saida: Path, cons: dict) -> dict | None:
    """O modelo do Power BI que o scanner gravou (powerbi_modelo.json), com cada gid de planilha trocado pelo nome da aba."""
    arq = POWERBI_MODELO
    if not arq.exists():
        return None
    mod = json.loads(arq.read_text(encoding="utf-8"))
    planilhas = {o["planilha"] for d in mod["datasets"] for t in d["tabelas"] for o in t.get("origens", [])
                 if o.get("tipo") == "sheets" and o.get("gid") and not o.get("aba")}
    cache = _abas_por_gid(planilhas, saida / "powerbi_gids_cache.json")
    fixos = {str(p): {str(g): a for g, a in m.items()} for p, m in (cons.get("powerbi_gids_fixos") or {}).items()}
    for d in mod["datasets"]:
        for t in d["tabelas"]:
            for o in t.get("origens", []):
                if o.get("tipo") == "sheets" and o.get("gid") and not o.get("aba"):
                    o["aba"] = (cache.get(o["planilha"], {}).get("abas", {}).get(o["gid"])
                                or fixos.get(o["planilha"], {}).get(o["gid"]))
    return mod


def gerar_linhagem(conn, inv, saida: Path) -> dict:
    _garantir_sqlglot()
    sys.path.insert(0, str(BASE))
    import linhagem
    inventario = {f"{s}.{t}": [c["nome"] for c in info["colunas"]] for (s, t), info in inv.items()}
    modelos, avisos = compilar_dbt(conn)
    fontes = yaml.safe_load(FONTES_YAML.read_text(encoding="utf-8")) if FONTES_YAML.exists() else {}
    agora = datetime.now(ZoneInfo("America/Recife")).strftime("%d/%m/%Y %H:%M")
    cons = consumidores()
    pbi = powerbi_modelo(saida, cons)
    g = linhagem.montar(inventario, modelos, fontes or {}, COPIAS, cons, gerado_em=agora, powerbi_modelo=pbi)
    g["avisos"] = avisos + g["avisos"]
    if pbi:
        g["powerbi"] = {"gerado_em": pbi.get("gerado_em"), "hash": pbi.get("hash"),
                        "certificado_vence_em": pbi.get("certificado_vence_em"),
                        "datasets": [{"nome": d["nome"], "hash": d["hash"], "tabelas": len(d["tabelas"]),
                                      "medidas": sum(len(t["medidas"]) for t in d["tabelas"]),
                                      "relatorios": [r["nome"] for r in d.get("relatorios", [])]} for d in pbi["datasets"]]}
        venc = pbi.get("certificado_vence_em")
        if venc and (datetime.fromisoformat(venc) - datetime.now()).days < 30:
            g["avisos"].insert(0, f"certificado do service principal do Power BI vence em {venc}: renovar (kb/11)")
    saida.mkdir(parents=True, exist_ok=True)
    tmp = saida / "linhagem.json.tmp"
    tmp.write_text(json.dumps(g, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(saida / "linhagem.json")
    return g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sem-comentarios", action="store_true")
    ap.add_argument("--sem-linhagem", action="store_true")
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
        falha = None
        if not a.sem_linhagem:
            try:
                g = gerar_linhagem(conn, inv, Path(a.saida))
                print(f"linhagem: {len(g['nos'])} nós, {len(g['arestas'])} arestas de tabela, "
                      f"{len(g['arestas_coluna'])} de coluna; avisos: {g['avisos']}")
            except Exception as e:  # noqa: BLE001 - a página e os comentários não dependem da linhagem
                falha = f"{type(e).__name__}: {e}"
    gerar_pagina(cat, inv, Path(a.saida))
    print(f"página: {len(inv)} tabelas no banco, {len(cat)} documentadas, em {a.saida}")
    if falha:  # comentários e página já feitos; a DAG fica vermelha para a linhagem velha não passar calada
        raise SystemExit(f"linhagem falhou: {falha}")


if __name__ == "__main__":
    main()
