"""Contribuição de modelos dbt pelo MCP (dbt_propor_modelo e companhia).

Fluxo:
  1. A proposta (camada, domínio, nome no padrao_nomenclaturas.md, SQL e documentação) passa por checagens
     de forma: nomes em snake_case com prefixo, SQL de um comando só, e Jinja restrito a {{ ref('…') }} e
     {{ source('…', '…') }}, e ref só de outra contribuição (nada de run_query, config, hooks ou blocos {% %}).
     Tabelas do projeto se leem pelo nome completo (mart_flowup.fct_tasks), como os modelos atuais fazem: o
     generate_schema_name da casa monta o schema com o target de cada DAG, então ref() a um modelo antigo não
     resolve igual em todo lugar.
  2. Teste isolado, em segundo plano: cópia do projeto dbt da tauren, o modelo construído num schema
     prop_<id> com o papel dw_proposta (só lê o que o dw_leitura lê e cria o próprio schema; não toca em
     tabela de produção). Resultado e contagem de linhas ficam na proposta.
  3. Validação conforme governanca.validacao do papel de quem propôs (padrão até 28/12/2026: gestao exige,
     aprovada por admin ou elevado; quem propôs nunca aprova a própria). Sem exigência, entra direto se o teste
     passou.
  4. Aplicada: o arquivo vai para models/contrib/<camada>_<dominio>/ do projeto dbt da tauren, e a DAG
     dbt_contribuicoes (no fim do pipeline_transformacao) passa a construí-lo. governanca.dbt_propostas com
     estado aplicada e no_git = false é a lista do que ainda precisa ir ao git (kb/10).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import yaml

import banco
import config
import papeis

log = logging.getLogger("mcp.contrib")

PROJETO = Path(os.environ.get("MCP_DBT_PROJETO", "/srv/dbt"))
CONTRIB = "models/contrib"
DBT = os.environ.get("MCP_DBT", "/home/airflow/.local/bin/dbt")
DW_PROPOSTA_PASSWORD = os.environ.get("DW_PROPOSTA_PASSWORD", "")
DW_HOST = os.environ.get("MCP_DW_HOST", "dw-db")

CAMADAS = ("stg", "int", "mart")
DOMINIO_RE = re.compile(r"[a-z][a-z0-9_]{1,30}")
NOME_RE = re.compile(r"(fct|dim|stg|int)_[a-z0-9_]{2,60}")
JINJA_RE = re.compile(r"\{\{(.*?)\}\}|\{%|%\}|\{#", re.S)
JINJA_OK = re.compile(r"\s*(ref\(\s*'contrib_[a-z0-9_]+'\s*\)|source\(\s*'[A-Za-z0-9_]+'\s*,\s*'[A-Za-z0-9_]+'\s*\))\s*")
TESTES_OK = {"not_null", "unique"}
_fila = threading.Semaphore(1)  # um teste por vez (a máquina é compartilhada com o Airflow)


def preparar_papel() -> None:
    """O papel dw_proposta dos testes isolados (chamado no início do MCP)."""
    if not DW_PROPOSTA_PASSWORD:
        log.warning("DW_PROPOSTA_PASSWORD ausente: dbt_propor_modelo não testa")
        return
    with banco.dw() as c:
        if not c.execute("select 1 from pg_roles where rolname = 'dw_proposta'").fetchone():
            c.execute("create role dw_proposta login")
        c.execute("alter role dw_proposta login nosuperuser nocreaterole nocreatedb password %s".replace("%s", "'" + DW_PROPOSTA_PASSWORD.replace("'", "''") + "'"))
        c.execute("alter role dw_proposta set statement_timeout = '600s'")
        c.execute("grant create on database postgres to dw_proposta")
        if c.execute("select 1 from pg_roles where rolname = 'dw_leitura'").fetchone():
            c.execute("grant dw_leitura to dw_proposta")


class Recusa(papeis.Recusa):
    pass


def _no(camada, dominio, nome):
    return f"contrib_{camada}_{dominio}__{nome}"


def _checar_sql(sql: str) -> str:
    s = (sql or "").strip()
    while s.endswith(";"):
        s = s[:-1].rstrip()
    if not s:
        raise Recusa("SQL vazio.")
    if len(s) > 20000:
        raise Recusa("SQL grande demais (limite de 20 000 caracteres): modelos grandes entram pelo git.")
    if ";" in s:
        raise Recusa("O SQL deve ser um único SELECT, sem ';' no meio.")
    for m in JINJA_RE.finditer(s):
        if m.group(1) is None or not JINJA_OK.fullmatch(m.group(1)):
            raise Recusa("Jinja não permitido: use só {{ ref('contrib_…') }} (outra contribuição) e {{ source('fonte', 'tabela') }}; "
                         "tabelas do projeto se leem pelo nome completo (ex.: mart_flowup.fct_tasks), como os modelos atuais. "
                         "Lógica com config, run_query ou blocos {% %} entra pelo git, revisada pela equipe DataOps.")
    if not re.match(r"(?is)\s*(with|select)\b", re.sub(r"--[^\n]*|/\*.*?\*/", "", s)):
        raise Recusa("O SQL deve começar por SELECT ou WITH.")
    return s


def _checar_doc(descricao: str, colunas) -> dict:
    out = {"descricao": (descricao or "").strip()[:2000], "colunas": []}
    if len(out["descricao"]) < 10:
        raise Recusa("Descreva o modelo (pelo menos 10 caracteres): vai para o catálogo.")
    for c in colunas or []:
        if not isinstance(c, dict) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", str(c.get("nome", ""))):
            raise Recusa("Cada coluna documentada precisa de 'nome' em snake_case (e 'descricao').")
        testes = [t for t in (c.get("testes") or []) if t]
        if not set(testes) <= TESTES_OK:
            raise Recusa("Testes aceitos por coluna: not_null, unique.")
        out["colunas"].append({"nome": c["nome"], "descricao": str(c.get("descricao", ""))[:500], "testes": testes})
    return out


def _yml(no: str, doc: dict) -> str:
    cols = [{"name": c["nome"], "description": c["descricao"], **({"tests": c["testes"]} if c["testes"] else {})}
            for c in doc["colunas"]]
    return yaml.safe_dump({"version": 2, "models": [{"name": no, "description": doc["descricao"], "columns": cols}]},
                          allow_unicode=True, sort_keys=False)


def _modelo(schema_literal: str, nome: str, sql: str) -> str:
    return ("-- Contribuição pelo MCP do Meka DW (governanca.dbt_propostas). Não editar à mão: proponha de novo.\n"
            f"{{{{ config(materialized='table', schema='_{schema_literal}', alias='{nome}', tags=['contrib']) }}}}\n\n"
            + sql + "\n")


def _modelos_existentes() -> set[str]:
    return {p.stem for p in (PROJETO / "models").rglob("*.sql")}


def propor(por: str, camada: str, dominio: str, nome: str, sql: str, descricao: str, colunas=None,
           agiliza_numero: str | None = None) -> dict:
    p = papeis.pessoa(por)
    if not p or p["papel"] not in ("gestao", "elevado", "admin"):
        raise Recusa(papeis.orientar_agiliza("gestao", "propor modelos dbt"))
    if camada not in CAMADAS:
        raise Recusa("camada: stg, int ou mart (padrao_nomenclaturas.md).")
    if not DOMINIO_RE.fullmatch(dominio or ""):
        raise Recusa("dominio em snake_case minúsculo (vira o schema <camada>_<dominio>, ex.: mart_gestao).")
    if not NOME_RE.fullmatch(nome or ""):
        raise Recusa("nome com prefixo fct_, dim_, stg_ ou int_, em snake_case minúsculo, no plural (ex.: fct_entregas_atrasadas).")
    sql = _checar_sql(sql)
    doc = _checar_doc(descricao, colunas)
    no = _no(camada, dominio, nome)
    schema = f"{camada}_{dominio}"
    existentes = _modelos_existentes()
    if nome in existentes or (no not in existentes and any(e.endswith("__" + nome) for e in existentes)):
        raise Recusa(f"Já existe um modelo chamado {nome} no projeto: escolha outro nome.")
    with banco.dw() as c:
        tabela = c.execute("select 1 from information_schema.tables where table_schema = %s and table_name = %s",
                           (schema, nome)).fetchone()
        if tabela and no not in existentes:
            raise Recusa(f"A tabela {schema}.{nome} já existe e não é de contribuição: escolha outro nome.")
        aberta = c.execute("select id from governanca.dbt_propostas where camada = %s and dominio = %s and nome = %s "
                           "and estado in ('testando', 'aguardando')", (camada, dominio, nome)).fetchone()
        if aberta:
            raise Recusa(f"Já há a proposta {aberta['id']} aberta para {schema}.{nome}: decida ou recuse aquela antes.")
        exige = papeis.regra_validacao(p["papel"])["exige_validacao"]
        r = c.execute("""insert into governanca.dbt_propostas (por, papel_autor, camada, dominio, nome, descricao, sql, yml,
                         exige_validacao, agiliza_numero) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                      (por, p["papel"], camada, dominio, nome, doc["descricao"], sql, _yml(no, doc), exige, agiliza_numero)).fetchone()
        papeis.vincular_agiliza(c, "proposta_dbt", str(r["id"]), agiliza_numero, por)
    pid = r["id"]
    threading.Thread(target=_testar, args=(pid,), daemon=True, name=f"proposta-{pid}").start()
    return {"id": pid, "estado": "testando", "modelo": no, "agiliza_numero": agiliza_numero, "tabela_final": f"{schema}.{nome}", "exige_validacao": exige,
            "proximo_passo": "acompanhe com dbt_ver_proposta (o teste leva de 1 a 3 minutos)"}


def _rodar_dbt(dir_proj: Path, no: str, schema_teste: str) -> tuple[int, str]:
    prof = dir_proj / "_perfis"
    prof.mkdir()
    (prof / "profiles.yml").write_text(yaml.safe_dump({"meka_dw_postgres": {"target": "dev", "outputs": {"dev": {
        "type": "postgres", "host": DW_HOST, "user": "dw_proposta", "password": DW_PROPOSTA_PASSWORD,
        "dbname": "postgres", "schema": schema_teste, "port": 5432, "threads": 1}}}}), encoding="utf-8")
    env = {**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false", "DBT_NO_PRINT": "false"}
    cmd = [DBT, "--no-use-colors", "build", "--select", no, "--project-dir", str(dir_proj), "--profiles-dir", str(prof),
           "--target-path", str(dir_proj / "target"), "--log-path", str(dir_proj / "logs")]
    try:
        r = subprocess.run(cmd, cwd=dir_proj, env=env, capture_output=True, text=True, timeout=900)
        saida = (r.stdout or "") + (r.stderr or "")
        return r.returncode, saida
    except subprocess.TimeoutExpired:
        return 124, "dbt passou de 15 minutos e foi interrompido"


def _limpar_log(saida: str) -> str:
    linhas = [l for l in saida.splitlines() if l.strip() and DW_PROPOSTA_PASSWORD not in l]
    return "\n".join(linhas[-60:])


def _testar(pid: int) -> None:
    with _fila:
        try:
            with banco.dw() as c:
                pr = c.execute("select * from governanca.dbt_propostas where id = %s", (pid,)).fetchone()
            no = _no(pr["camada"], pr["dominio"], pr["nome"])
            schema_teste = f"prop_{pid}"
            with tempfile.TemporaryDirectory(prefix="proposta-") as tmp:
                d = Path(tmp) / "projeto"
                shutil.copytree(PROJETO, d, ignore=shutil.ignore_patterns("target", "logs", "IGNORE", "__pycache__"))
                dest = d / CONTRIB / f"{pr['camada']}_{pr['dominio']}"
                dest.mkdir(parents=True, exist_ok=True)
                for velho in dest.glob(no + ".*"):
                    velho.unlink()
                (dest / f"{no}.sql").write_text(_modelo(schema_teste, pr["nome"], pr["sql"]), encoding="utf-8")
                (dest / f"_{no}.yml").write_text(pr["yml"], encoding="utf-8")
                if not DW_PROPOSTA_PASSWORD:
                    rc, saida = 1, "MCP sem DW_PROPOSTA_PASSWORD: teste isolado indisponível"
                else:
                    rc, saida = _rodar_dbt(d, no, schema_teste)
            linhas = None
            if rc == 0:
                with banco.dw() as c:
                    linhas = c.execute(f'select count(*) n from "{schema_teste}"."{pr["nome"]}"').fetchone()["n"]
            estado = "falhou" if rc != 0 else ("aguardando" if pr["exige_validacao"] else "testando")
            with banco.dw() as c:
                c.execute("update governanca.dbt_propostas set estado = %s, resultado = %s, linhas_teste = %s where id = %s",
                          (estado, _limpar_log(saida), linhas, pid))
            if rc == 0 and not pr["exige_validacao"]:
                _aplicar(pid, pr["por"], "sem validação exigida para o papel " + pr["papel_autor"])
            if rc != 0:
                _derrubar_schema(pid)
        except Exception as e:
            log.exception("teste da proposta %s", pid)
            with banco.dw() as c:
                c.execute("update governanca.dbt_propostas set estado = 'falhou', resultado = %s where id = %s",
                          (f"erro interno no teste: {type(e).__name__}", pid))


def _derrubar_schema(pid: int) -> None:
    with banco.dw() as c:
        c.execute(f'drop schema if exists "prop_{int(pid)}" cascade')


def _aplicar(pid: int, por: str, motivo: str) -> dict:
    with banco.dw() as c:
        pr = c.execute("select * from governanca.dbt_propostas where id = %s for update", (pid,)).fetchone()
        no = _no(pr["camada"], pr["dominio"], pr["nome"])
        dest = PROJETO / CONTRIB / f"{pr['camada']}_{pr['dominio']}"
        dest.mkdir(parents=True, exist_ok=True)
        (dest / f"{no}.sql").write_text(_modelo(f"{pr['camada']}_{pr['dominio']}", pr["nome"], pr["sql"]), encoding="utf-8")
        (dest / f"_{no}.yml").write_text(pr["yml"], encoding="utf-8")
        caminho = str((dest / f"{no}.sql").relative_to(PROJETO))
        c.execute("update governanca.dbt_propostas set estado = 'substituida' where camada = %s and dominio = %s and nome = %s "
                  "and estado = 'aplicada' and id <> %s", (pr["camada"], pr["dominio"], pr["nome"], pid))
        c.execute("""update governanca.dbt_propostas set estado = 'aplicada', decidida_por = %s, decidida_em = now(),
                     motivo = %s, caminho = %s where id = %s""", (por, motivo[:500], caminho, pid))
    _derrubar_schema(pid)
    disparo = None
    try:  # a tabela final aparece já, sem esperar o próximo ciclo (melhor esforço)
        import airflow_api
        airflow_api.api("POST", "/dags/dbt_contribuicoes/dagRuns",
                        {"logical_date": None, "note": f"proposta {pid} aplicada por {por} (Meka Gateway)"})
        disparo = "dbt_contribuicoes disparada"
    except Exception as e:
        disparo = f"não disparou agora ({type(e).__name__}); entra no próximo pipeline_transformacao"
    return {"id": pid, "estado": "aplicada", "caminho": caminho, "construcao": disparo}


def ver(pid: int) -> dict:
    with banco.dw() as c:
        pr = c.execute("select * from governanca.dbt_propostas where id = %s", (int(pid),)).fetchone()
    if not pr:
        raise Recusa(f"Proposta {pid} não existe.")
    return dict(pr)


def listar(estado: str | None = None, limite: int = 50) -> list[dict]:
    with banco.dw() as c:
        if estado:
            return c.execute("""select id, criada_em, por, papel_autor, camada, dominio, nome, estado, exige_validacao,
                                linhas_teste, decidida_por, caminho, no_git, agiliza_numero from governanca.dbt_propostas
                                where estado = %s order by id desc limit %s""", (estado, limite)).fetchall()
        return c.execute("""select id, criada_em, por, papel_autor, camada, dominio, nome, estado, exige_validacao,
                            linhas_teste, decidida_por, caminho, no_git, agiliza_numero from governanca.dbt_propostas
                            order by id desc limit %s""", (limite,)).fetchall()


def aprovar(por: str, pid: int) -> dict:
    pr = ver(pid)
    if pr["estado"] != "aguardando":
        raise Recusa(f"A proposta {pid} está '{pr['estado']}': só se aprova a que passou no teste e aguarda validação.")
    if pr["por"] == por:
        raise Recusa("Quem propôs não aprova a própria proposta.")
    if not papeis.pode_aprovar(por, pr["papel_autor"]):
        regra = papeis.regra_validacao(pr["papel_autor"])
        raise Recusa(papeis.orientar_agiliza(" ou ".join(regra["aprovadores"]), f"aprovar propostas de {pr['papel_autor']}")
                     .replace("Sem permissão:", f"Propostas de {pr['papel_autor']} são aprovadas por {', '.join(regra['aprovadores'])}. Sem permissão:"))
    return _aplicar(int(pid), por, "aprovada")


def recusar(por: str, pid: int, motivo: str) -> dict:
    pr = ver(pid)
    if pr["estado"] not in ("aguardando", "falhou", "testando"):
        raise Recusa(f"A proposta {pid} está '{pr['estado']}' e não pode ser recusada.")
    if pr["por"] != por and not papeis.pode_aprovar(por, pr["papel_autor"]):
        raise Recusa("Só quem propôs (desistindo) ou quem pode aprová-la recusa uma proposta.")
    motivo = (motivo or "").strip()
    if len(motivo) < 5:
        raise Recusa("Informe o motivo da recusa (pelo menos 5 caracteres).")
    with banco.dw() as c:
        c.execute("""update governanca.dbt_propostas set estado = 'recusada', decidida_por = %s, decidida_em = now(),
                     motivo = %s where id = %s""", (por, motivo[:500], int(pid)))
    _derrubar_schema(int(pid))
    return {"id": int(pid), "estado": "recusada"}


def listar_modelos() -> list[dict]:
    out = []
    for p in sorted((PROJETO / "models").rglob("*.sql")):
        rel = p.relative_to(PROJETO / "models")
        out.append({"modelo": p.stem, "pasta": str(rel.parent), "contribuicao": rel.parts[0] == "contrib"})
    return out
