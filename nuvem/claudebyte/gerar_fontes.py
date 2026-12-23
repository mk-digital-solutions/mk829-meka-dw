"""Gera o fontes.yaml do Claude-byte a partir do estado do Airbyte que veio no recon.

    python3 gerar_fontes.py <pasta do recon extraída> > fontes.yaml

Lê airbyte/config/{connection,actor,actor_definition}.jsonl (uma linha row_to_json por registro).
Cada conexão Google Sheets vira uma entrada de `sheets` (spreadsheet_id, schema = namespace,
prefixo = prefix da conexão, abas = streams selecionadas, ativo = status active). A conexão MySQL
do Flowup vira `flowup.tabelas`. Credenciais não saem daqui: o Airbyte as guarda no secret store e
o Claude-byte usa as do .env da VM.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml


def jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for linha in p.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha.startswith("{"):
            out.append(json.loads(linha))
    return out


def id_planilha(cfg: dict) -> str | None:
    v = cfg.get("spreadsheet_id") or cfg.get("spreadsheetId") or ""
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", v)
    return m.group(1) if m else (v or None)


def streams(catalogo: dict) -> list[str]:
    nomes = []
    for s in (catalogo or {}).get("streams", []):
        cfg = s.get("config") or {}
        if cfg and cfg.get("selected") is False:
            continue
        st = s.get("stream") or {}
        if not st.get("name"):
            continue
        # campos que o Airbyte grava (catálogo da conexão); sem a lista, entram todos os cabeçalhos
        campos = [f["name"] for f in (s.get("fields") or []) if f.get("name")]
        if not campos:
            campos = list(((st.get("json_schema") or st.get("jsonSchema") or {}).get("properties") or {}).keys())
        nomes.append({"aba": st["name"], "colunas": campos} if campos else st["name"])
    return nomes


def main(pasta: str):
    base = Path(pasta) / "airbyte" / "config"
    defs = {d["id"]: d for d in jsonl(base / "actor_definition.jsonl")}
    atores = {a["id"]: a for a in jsonl(base / "actor.jsonl")}
    sheets, flowup_tabs, flowup_prefixo, avisos = [], [], "fct_", []
    flowup_cols: dict[str, list[str]] = {}
    for c in sorted(jsonl(base / "connection.jsonl"), key=lambda x: x.get("name", "")):
        if c.get("status") == "deprecated":
            continue
        src = atores.get(c["source_id"], {})
        dst = atores.get(c["destination_id"], {})
        tipo = (defs.get(src.get("actor_definition_id"), {}).get("name") or "").lower()
        ns = c.get("namespace_format") if c.get("namespace_definition") == "customformat" else None
        if not ns or "${" in (ns or ""):
            ns = (dst.get("configuration") or {}).get("schema", "public")
        prefixo = c.get("prefix") or ""
        abas = streams(c.get("catalog"))
        if "google sheets" in tipo or "google-sheets" in tipo:
            sid = id_planilha(src.get("configuration") or {})
            if not sid:
                avisos.append(f"{c['name']}: sem spreadsheet_id")
                continue
            sheets.append({
                "nome": re.sub(r"[^a-z0-9_]+", "_", (prefixo.rstrip("_") or c["name"]).lower()),
                "conexao_airbyte": c["name"],
                "spreadsheet_id": sid,
                "schema": ns,
                "prefixo": prefixo,
                "abas": abas,
                "ativo": c.get("status") == "active",
            })
        elif "mysql" in tipo or "mariadb" in tipo:
            flowup_prefixo = prefixo or flowup_prefixo
            flowup_tabs += [n for n in (a if isinstance(a, str) else a["aba"] for a in abas) if n not in flowup_tabs]
            for a in abas:
                if isinstance(a, dict):
                    flowup_cols[a["aba"]] = a["colunas"]
        else:
            avisos.append(f"{c['name']}: fonte '{tipo}' fica com a configuração manual (odata)")
    doc = {
        "sheets": sheets,
        "flowup": {"schema": "raw_flowup", "prefixo": flowup_prefixo, "tabelas": sorted(flowup_tabs),
                   "colunas": {t: flowup_cols[t] for t in sorted(flowup_cols)}},
        "odata": [{"nome": "agilizatronik", "schema": "raw_agilizatronik",
                   "tabela": "fct_Meka_OData_Agilizatronik", "url_env": "AGILIZA_ODATA_URL"}],
    }
    print("# gerado por gerar_fontes.py a partir do recon; revise antes de usar")
    for a in avisos:
        print(f"# aviso: {a}")
    print(yaml.dump(doc, allow_unicode=True, sort_keys=False, width=120))


if __name__ == "__main__":
    main(sys.argv[1])
