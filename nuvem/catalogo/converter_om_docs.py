"""Converte as descrições das DAGs om_docs_* (OpenMetadata) no catálogo YAML do Claude-Metadata.

Roda uma vez, no repositório: lê os dicionários de topo (DESCRICOES, COLUNAS, TIER_*) por AST, sem
executar as DAGs, e grava catalogo/tabelas/<schema>/<tabela>.yml. Depois disso o YAML é a fonte.

    python3 nuvem/catalogo/converter_om_docs.py
"""
from __future__ import annotations

import ast
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
DAGS = RAIZ / "Backup_Airflow" / "dags"
SAIDA = Path(__file__).resolve().parent / "tabelas"

ARQUIVOS = {
    "om_docs_flowup_mart.py": ("mart_flowup", "Flowup (MySQL)"),
    "om_docs_cronogramas_mart.py": ("mart_cronogramas", "Planilhas de cronograma (Google Sheets)"),
    "om_docs_agilizatronik_mart.py": ("mart_agilizatronik", "Agilizatronik (OData)"),
    "om_docs_planilhas_mart.py": ("mart_planilhas", "Planilhas de alocação e cadastros (Google Sheets)"),
}


def _consts(caminho: Path) -> dict:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    out = {}
    for no in arvore.body:
        if isinstance(no, (ast.Assign, ast.AnnAssign)):
            alvos = no.targets if isinstance(no, ast.Assign) else [no.target]
            for a in alvos:
                if isinstance(a, ast.Name):
                    try:
                        out[a.id] = ast.literal_eval(no.value)
                    except Exception:
                        pass
    return out


class _Literal(str):
    pass


def _bloco(dumper, s):
    return dumper.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None)


yaml.add_representer(_Literal, _bloco)


def main():
    total_t = total_c = 0
    for arq, (schema, fonte) in ARQUIVOS.items():
        c = _consts(DAGS / arq)
        desc = c.get("DESCRICOES", {})
        cols = c.get("COLUNAS", {})
        tier_padrao = c.get("TIER_DEFAULT", "Tier.Tier2")
        tiers = c.get("TIER_OVERRIDES", {})
        extras = c.get("COMPOSICAO_EXPLICITAS", {})
        for tabela in sorted(set(desc) | set(cols)):
            colunas = dict(cols.get(tabela, {}))
            if tabela == "COMPOSICAO_PROJETOS" and isinstance(extras, dict):
                for k, v in extras.items():
                    colunas.setdefault(k, v)
            doc = {
                "schema": schema,
                "tabela": tabela,
                "descricao": _Literal(desc.get(tabela, "").strip()),
                "camada": "mart",
                "fonte": fonte,
                "dominio": "Meka DW",
                "dono": "mkadmin",
                "tier": tiers.get(tabela, tier_padrao).replace("Tier.", ""),
                "colunas": {k: _Literal(str(v).strip()) for k, v in colunas.items()},
            }
            if tabela == "COMPOSICAO_PROJETOS":
                doc["regras_colunas"] = [
                    {"prefixo": "HH_", "descricao": "Horas-homem previstas do cargo na composição."},
                    {"prefixo": "Comissao_", "descricao": "Comissão prevista do cargo na composição."},
                    {"prefixo": "Valor_", "descricao": "Valor previsto do item na composição."},
                    {"prefixo": "", "descricao": "Alocação ou quantidade do cargo na composição."},
                ]
            destino = SAIDA / schema / f"{tabela}.yml"
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(yaml.dump(doc, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8")
            total_t += 1
            total_c += len(colunas)
    print(f"{total_t} tabelas, {total_c} colunas descritas em {SAIDA}")


if __name__ == "__main__":
    main()
