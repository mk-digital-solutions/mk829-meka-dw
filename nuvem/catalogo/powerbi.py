"""Modelo semântico do Power BI no Claude-Metadata, lido pelo scanner (API de admin só leitura).

Entrada: o resultado de admin/workspaces/getInfo + scanResult (datasetSchema e datasetExpressions), gravado por
ferramentas/powerbi/scanner.py na tauren. Saída: powerbi_modelo.json, com cada conjunto de dados, suas tabelas,
colunas, colunas calculadas e medidas (com o DAX), a origem de cada tabela lida do Power Query e o hash do modelo.

O hash sai só do que muda o cálculo (tabelas, colunas, medidas, expressões M e relações), nunca de data, layout
ou visual: decisão do Hugo em 24/12/2026 (sem Build, sem camada visual). Mudou o hash, o modelo mudou.

Sem dependência fora da biblioteca padrão: roda no venv da tauren e dentro do Airflow.
"""
from __future__ import annotations

import hashlib
import json
import re

# ------------------------------------------------------------------ normalização do scanResult
def _tabela(t: dict) -> dict:
    cols, calc = [], {}
    for c in t.get("columns") or []:
        cols.append({"nome": c["name"], "tipo": c.get("dataType"), "oculta": bool(c.get("isHidden"))})
        if c.get("expression"):
            calc[c["name"]] = c["expression"]
    medidas = {m["name"]: (m.get("expression") or "") for m in t.get("measures") or []}
    desc = {m["name"]: m["description"] for m in t.get("measures") or [] if m.get("description")}
    fonte = "\n".join(s.get("expression") or "" for s in t.get("source") or []).strip()
    return {"nome": t["name"], "oculta": bool(t.get("isHidden")), "colunas": cols, "calculadas": calc,
            "medidas": medidas, "descricao_medidas": desc, "m": fonte}


def hash_dataset(ds: dict) -> str:
    """sha256 do que define o cálculo do modelo, em forma canônica (ordem não importa)."""
    canon = {
        "tabelas": sorted(([t["nome"], sorted((c["nome"], c["tipo"] or "") for c in t["colunas"]),
                            sorted(t["calculadas"].items()), sorted(t["medidas"].items()), t["m"]]
                           for t in ds["tabelas"]), key=lambda x: x[0]),
        "expressoes": sorted(ds.get("expressoes", {}).items()),
        "relacoes": sorted(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in ds.get("relacoes", [])),
    }
    return hashlib.sha256(json.dumps(canon, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def normalizar(scan: dict, gerado_em: str | None = None) -> dict:
    datasets, relatorios = [], {}
    for w in scan.get("workspaces") or []:
        for r in w.get("reports") or []:
            relatorios.setdefault(r.get("datasetId"), []).append(
                {"id": r["id"], "nome": r.get("name"), "workspace": w.get("name"), "modificado_em": r.get("modifiedDateTime")})
        for d in w.get("datasets") or []:
            ds = {"id": d["id"], "nome": d.get("name"), "workspace": w.get("name"), "workspace_id": w.get("id"),
                  "tabelas": [_tabela(t) for t in d.get("tables") or []],
                  "expressoes": {e["name"]: e.get("expression") or "" for e in d.get("expressions") or []},
                  "relacoes": [{k: r.get(k) for k in ("fromTable", "fromColumn", "toTable", "toColumn", "crossFilteringBehavior")}
                               for r in d.get("relationships") or d.get("relations") or []],
                  "configurado_por": d.get("configuredBy"), "criado_em": d.get("createdDate")}
            if not ds["tabelas"]:   # conjunto sem esquema (Usage Metrics, push dataset): nada a mostrar
                continue
            ds["hash"] = hash_dataset(ds)
            ds["relatorios"] = []
            datasets.append(ds)
    contagem = {}
    for ds in datasets:
        contagem[ds["nome"]] = contagem.get(ds["nome"], 0) + 1
    for ds in datasets:
        if contagem[ds["nome"]] > 1:   # mesmo nome em dois workspaces ([APP] Financeiro): o workspace desempata
            ds["nome"] = f"{ds['nome']} ({ds['workspace']})"
        ds["relatorios"] = relatorios.get(ds["id"], [])
        for t in ds["tabelas"]:
            t["origens"] = origens_m(t["m"], ds)
    return {"gerado_em": gerado_em, "fonte": "scanner (admin/workspaces/getInfo)", "datasets": datasets,
            "hash": hashlib.sha256("".join(sorted(d["hash"] for d in datasets)).encode()).hexdigest()}


# ------------------------------------------------------------------ Power Query: de onde a tabela lê
RE_PG = re.compile(r'PostgreSQL\.Database\(\s*"([^"]+)"\s*,\s*"([^"]+)"', re.I)
RE_ITEM = re.compile(r'\[\s*Schema\s*=\s*"([^"]+)"\s*,\s*Item\s*=\s*"([^"]+)"\s*\]', re.I)
RE_SQL_FROM = re.compile(r'\b(?:from|join)\s+"?([a-z_][a-z0-9_]*)"?\s*\.\s*"?([a-z_][a-z0-9_]*)"?', re.I)
RE_PLANILHA = re.compile(r'docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})')
RE_GID = re.compile(r'[?&#]gid=(\d+)')
RE_ABA = re.compile(r'\[\s*name\s*=\s*"([^"]+)"\s*(?:,\s*ItemKind\s*=\s*"(?:Sheet|Table)")?\s*\]', re.I)
RE_REF = re.compile(r'#"([^"]+)"|\b([A-Za-z_][A-Za-z0-9_]*)\b')


def _expandir(m: str, ds: dict, prof: int = 0) -> str:
    """Junta ao M da tabela o M das consultas que ele cita (#"Outra consulta"), até 4 níveis."""
    if prof > 4 or not m:
        return m or ""
    nomes = {**ds.get("expressoes", {}), **{t["nome"]: t["m"] for t in ds["tabelas"]}}
    extra = []
    for a, b in RE_REF.findall(m):
        n = a or b
        if n in nomes and nomes[n] and nomes[n] != m:
            extra.append(_expandir(nomes[n], ds, prof + 1))
    return "\n".join([m] + extra)


def origens_m(m: str, ds: dict) -> list[dict]:
    texto = _expandir(m, ds)
    out, vistos = [], set()

    def add(o):
        k = json.dumps(o, sort_keys=True)
        if k not in vistos:
            vistos.add(k)
            out.append(o)

    if RE_PG.search(texto):
        host = RE_PG.search(texto).group(1)
        itens = RE_ITEM.findall(texto)
        for s, t in itens:
            add({"tipo": "dw", "tabela": f"{s}.{t}", "host": host, "exata": True})
        if not itens:
            for s, t in RE_SQL_FROM.findall(texto):
                add({"tipo": "dw", "tabela": f"{s}.{t}", "host": host, "exata": False, "nota": "SQL nativo no Power Query"})
    for pid in dict.fromkeys(RE_PLANILHA.findall(texto)):
        abas = [a for a in RE_ABA.findall(texto)]
        gids = RE_GID.findall(texto)
        if abas:
            for a in dict.fromkeys(abas):
                add({"tipo": "sheets", "planilha": pid, "aba": a, "exata": True})
        elif gids:
            for g in dict.fromkeys(gids):
                add({"tipo": "sheets", "planilha": pid, "gid": g, "exata": True})
        else:
            add({"tipo": "sheets", "planilha": pid, "exata": False})
    if not out and texto.strip():
        m0 = re.search(r'\b([A-Z][A-Za-z]+(?:\.[A-Z][A-Za-z]+)+)\s*\(', texto)
        if m0 and not m0.group(1).startswith(("Table.", "List.", "Text.", "Number.", "Date", "Record.", "Value.")):
            add({"tipo": "outro", "conector": m0.group(1)})
    return out


# ------------------------------------------------------------------ DAX: quais colunas e medidas uma expressão usa
RE_DAX_REF = re.compile(r"(?:'((?:[^']|'')+)'|(?<![\w.])([A-Za-z_]\w*))?\[([^\]]+)\]")
RE_DAX_STR = re.compile(r'"(?:[^"]|"")*"')
RE_DAX_COMENT = re.compile(r"//[^\n]*|--[^\n]*|/\*.*?\*/", re.S)


def refs_dax(expr: str, tabela_atual: str, ds: dict) -> list[tuple[str, str]]:
    """(tabela, coluna ou medida) citadas no DAX. [X] sem tabela: medida do conjunto ou coluna da própria tabela."""
    if not expr:
        return []
    e = RE_DAX_COMENT.sub(" ", RE_DAX_STR.sub('""', expr))
    tabelas = {t["nome"]: t for t in ds["tabelas"]}
    casa_medida = {mn: t["nome"] for t in ds["tabelas"] for mn in t["medidas"]}
    out = []
    for q, nq, c in RE_DAX_REF.findall(e):
        tn = q.replace("''", "'") if q else nq
        if tn:
            if tn in tabelas:
                out.append((tn, c))
        elif c in casa_medida:
            out.append((casa_medida[c], c))
        elif tabela_atual in tabelas:
            out.append((tabela_atual, c))
    return list(dict.fromkeys(out))
