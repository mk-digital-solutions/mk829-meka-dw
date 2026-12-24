"""Ajusta as DAGs de produção (copiadas do recon por montar_dags.sh) para rodar na nuvem.

    python3 ajustar_dags.py <pasta dags>

Mexe só no que a migração muda, e falha alto se o texto de produção não for o esperado (para
ninguém achar que o ajuste foi aplicado quando não foi):

1. pipeline_transformacao: a escrita na Planilha de Gestão (sheets_planilha_gestao) só entra na
   cadeia com a Variable `nuvem_escreve_planilha_gestao` = "sim". Antes da virada, o on-prem é quem
   escreve, e o clone não pode escrever junto. No fim de cada ciclo entra o Claude-Metadata, que
   reaplica as descrições nos marts recriados, e logo antes dele a dbt_contribuicoes (modelos dbt
   aprovados pelo MCP do DW, em models/contrib).
2. dbt_planilhas_raw: o mapa sync_id -> conexão do BANCO_BI sai do controle do Claude-byte
   (claudebyte.execucoes + fontes.yaml) e não mais da API do Airbyte.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

D = Path(sys.argv[1] if len(sys.argv) > 1 else "dags")
MARCA = "# [nuvem] ajustado por ajustar_dags.py"


def trocar(caminho: Path, antigo: str, novo: str) -> None:
    s = caminho.read_text(encoding="utf-8")
    if MARCA in s:
        print(f"{caminho.name}: já ajustado")
        return
    if s.count(antigo) != 1:
        raise SystemExit(f"{caminho.name}: trecho esperado não encontrado ({s.count(antigo)}x). Revisar à mão.")
    caminho.write_text(MARCA + "\n" + s.replace(antigo, novo), encoding="utf-8")
    print(f"{caminho.name}: ajustado")


# 1. pipeline_transformacao
trocar(
    D / "pipeline_transformacao.py",
    '''CADEIAS = [
    ["dbt_cronogramas_stg", "dbt_cronogramas_int", "dbt_cronogramas_mart", "sheets_planilha_gestao"],''',
    '''from airflow.sdk import Variable

# Na nuvem, a Planilha de Gestão só é escrita depois da virada (Variable nuvem_escreve_planilha_gestao=sim).
try:
    _ESCREVE_PLANILHA = Variable.get("nuvem_escreve_planilha_gestao", default="nao") == "sim"
except Exception:
    _ESCREVE_PLANILHA = False

CADEIAS = [
    ["dbt_cronogramas_stg", "dbt_cronogramas_int", "dbt_cronogramas_mart"]
    + (["sheets_planilha_gestao"] if _ESCREVE_PLANILHA else []),''',
)
p = D / "pipeline_transformacao.py"
s = p.read_text(encoding="utf-8")
if '["claudemetadata_catalogo"]' not in s:
    s2 = s.replace('    ["dbt_mmgp_mart"],\n]', '    ["dbt_mmgp_mart"],\n    ["claudemetadata_catalogo"],  # descrições do catálogo nos marts recriados\n]')
    if s2 == s:
        raise SystemExit("pipeline_transformacao.py: fim de CADEIAS não encontrado")
    p.write_text(s2, encoding="utf-8")
# contribuições de modelos dbt pelo MCP (dbt_contribuicoes): depois dos marts que elas leem, antes do catálogo
s = p.read_text(encoding="utf-8")
if '["dbt_contribuicoes"]' not in s:
    s2 = s.replace('    ["claudemetadata_catalogo"],', '    ["dbt_contribuicoes"],  # modelos aprovados pelo MCP (models/contrib)\n    ["claudemetadata_catalogo"],', 1)
    if s2 == s:
        raise SystemExit("pipeline_transformacao.py: claudemetadata_catalogo não encontrado em CADEIAS")
    p.write_text(s2, encoding="utf-8")

# 2. dbt_planilhas_raw
p = D / "dbt_planilhas_raw.py"
s = p.read_text(encoding="utf-8")
if MARCA not in s:
    m = re.search(r"def mapear_sincronizacoes_banco_bi\(\*\*context\):.*?\n\n\nwith DAG\(", s, flags=re.S)
    if not m:
        raise SystemExit("dbt_planilhas_raw.py: função mapear_sincronizacoes_banco_bi não encontrada")
    nova = '''def mapear_sincronizacoes_banco_bi(**context):
    """
    Nuvem: o vínculo sync_id -> conexão vem do Claude-byte. Cada execução fica em
    claudebyte.execucoes (sync_id, fonte "sheets:<nome>") e o fontes.yaml guarda o nome da
    conexão do Airbyte que a fonte substituiu ("google_sheets_hugo_leite → Postgres_mkdw"),
    que é o que o modelo fct_banco_bi_colaboradores usa para achar o NOME_B1.
    """
    import os
    import yaml

    cfg = yaml.safe_load(open(os.environ.get("CLAUDEBYTE_CONFIG", "/opt/airflow/claudebyte/fontes.yaml"))) or {}
    nomes = {
        f"sheets:{f['nome']}": (f.get("conexao_airbyte") or f"google_sheets_{f['nome']}").split("→")[0].strip()
        for f in cfg.get("sheets", [])
    }
    hook = PostgresHook(postgres_conn_id=PG_CONN_ID)
    hook.run(f"""
        CREATE SCHEMA IF NOT EXISTS audit_airbyte;
        CREATE TABLE IF NOT EXISTS {MAPA_TABELA} (
            sync_id         bigint PRIMARY KEY,
            connection_id   text NOT NULL,
            conexao_airbyte text NOT NULL,
            atualizado_em   timestamptz NOT NULL DEFAULT now()
        );
    """)
    sync_ids = [r[0] for r in hook.get_records(
        """SELECT DISTINCT (_airbyte_meta ->> 'sync_id')::bigint
           FROM raw_planilhas."BANCO_BI"
           WHERE _airbyte_meta ? 'sync_id'"""
    )]
    if not sync_ids:
        logger.info("BANCO_BI sem sync_id")
        return
    execucoes = hook.get_records(
        "SELECT DISTINCT sync_id, fonte FROM claudebyte.execucoes WHERE sync_id = ANY(%s)", parameters=(sync_ids,)
    )
    linhas = [(sid, fonte, nomes.get(fonte, fonte.split(":", 1)[-1]), datetime.now()) for sid, fonte in execucoes]
    if linhas:
        hook.insert_rows(
            MAPA_TABELA,
            linhas,
            target_fields=["sync_id", "connection_id", "conexao_airbyte", "atualizado_em"],
            replace=True,
            replace_index="sync_id",
        )
    logger.info("%d sync_id(s) em BANCO_BI, %d mapeado(s) pelo Claude-byte", len(sync_ids), len(linhas))


with DAG('''
    s = s[: m.start()] + nova + s[m.end():]
    s = s.replace("import requests\n", "")
    p.write_text(MARCA + "\n" + s, encoding="utf-8")
    print("dbt_planilhas_raw.py: ajustado")
else:
    print("dbt_planilhas_raw.py: já ajustado")
