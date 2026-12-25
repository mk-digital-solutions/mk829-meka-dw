"""Linhagem do Claude-Metadata: tabela e coluna, da fonte do Claude-byte ao consumidor.

    python3 -m unittest discover -s nuvem/catalogo/testes -v      (no repositório, com sqlglot e PyYAML)
    docker exec -w /opt/airflow/catalogo airflow-airflow-scheduler-1 python -m unittest discover -s testes -v

Ponto de teste: linhagem.montar(...) recebe o que o DW, o dbt e o Claude-byte dizem e devolve o grafo que a tela e o
MCP leem; linhagem.consultar(...) é a pergunta "de onde vem / para onde vai" que os dois fazem. Dados fictícios.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import linhagem  # noqa: E402

# union_relations do dbt_utils, como sai compilado no stg dos cronogramas (a 2ª tabela não tem a coluna VALOR)
SQL_STG = '''
WITH source_data AS (
    (
        select cast('"postgres"."raw_cron"."mk1_00___ENTREGAS"' as TEXT) as tabela_origem,
               cast("_airbyte_raw_id" as character varying) as "_airbyte_raw_id",
               cast("ENTREGA" as character varying) as "ENTREGA",
               cast("VALOR" as character varying) as "VALOR"
        from "postgres"."raw_cron"."mk1_00___ENTREGAS"
    )
    union all
    (
        select cast('"postgres"."raw_cron"."mk2_00___ENTREGAS"' as TEXT) as tabela_origem,
               cast("_airbyte_raw_id" as character varying) as "_airbyte_raw_id",
               cast("ENTREGA" as character varying) as "ENTREGA",
               cast(null as character varying) as "VALOR"
        from "postgres"."raw_cron"."mk2_00___ENTREGAS"
    )
)
SELECT
    LOWER(SUBSTRING(tabela_origem FROM '(?i)mk[0-9]+')) as codigo_cronograma,
    tabela_origem,
    "_airbyte_raw_id",
    "ENTREGA",
    CASE WHEN trim("VALOR") ~ '^\\d+$' THEN trim("VALOR")::numeric ELSE NULL END AS "VALOR"
FROM source_data
'''

SQL_MART = '''SELECT COALESCE("ENTREGA", '') AS "ENTREGA", COALESCE("VALOR", 0) AS "VALOR", codigo_cronograma
FROM "postgres"."stg_cron"."fct_entregas"'''

# CTE + LATERAL + JOIN com outra camada, como o fct_banco_bi
SQL_BANCO_BI = '''
WITH source_data AS (
    (select cast('"postgres"."raw_pl"."ana_BANCO_BI"' as TEXT) as tabela_origem, cast("_Entrega_" as varchar) as "_Entrega_",
            cast("HORAS" as varchar) as "HORAS" from "postgres"."raw_pl"."ana_BANCO_BI")
),
banco AS (
    SELECT LOWER(SUBSTRING(tabela_origem FROM '([A-Za-z0-9_]+)_BANCO_BI')) AS colaborador_planilha, tabela_origem,
           "_Entrega_", CASE WHEN "HORAS" ~ '^\\d+$' THEN "HORAS"::numeric END AS "HORAS"
    FROM source_data
),
donos AS (SELECT DISTINCT colaborador_planilha AS slug FROM banco),
entregas AS (
    SELECT upper("CENTRO_DE_CUSTO") AS centro_de_custo, max("DATA_DE_CONCLUSAO") AS data_de_conclusao
    FROM mart_cron.fct_entregas GROUP BY 1
)
SELECT
    COALESCE(col_real.slug, bc.colaborador_planilha) AS colaborador_planilha,
    bc."HORAS",
    e.data_de_conclusao AS "DATA_DE_CONCLUSAO"
FROM banco bc
LEFT JOIN LATERAL (SELECT d.slug FROM donos d LIMIT 1) col_real ON true
LEFT JOIN entregas e ON e.centro_de_custo = bc."_Entrega_"
'''

INVENTARIO = {
    "raw_cron.mk1_00___ENTREGAS": ["_airbyte_raw_id", "ENTREGA", "VALOR"],
    "raw_cron.mk2_00___ENTREGAS": ["_airbyte_raw_id", "ENTREGA"],
    "stg_cron.fct_entregas": ["codigo_cronograma", "tabela_origem", "_airbyte_raw_id", "ENTREGA", "VALOR"],
    "mart_cron.fct_entregas": ["ENTREGA", "VALOR", "codigo_cronograma", "CENTRO_DE_CUSTO", "DATA_DE_CONCLUSAO"],
    "public.ana_BANCO_BI": ["_airbyte_raw_id", "_Entrega_", "HORAS"],
    "raw_pl.ana_BANCO_BI": ["_airbyte_raw_id", "_Entrega_", "HORAS"],
    "stg_pl.fct_banco_bi": ["colaborador_planilha", "HORAS", "DATA_DE_CONCLUSAO"],
    "mart_pl.fct_banco_bi": ["colaborador_planilha", "HORAS", "DATA_DE_CONCLUSAO"],
    "raw_fu.fct_tasks": ["id", "titulo"],
    "mart_fu.fct_tasks": ["id", "titulo"],
}

MODELOS = [
    {"modelo": "entregas_stg", "relacao": "stg_cron.fct_entregas", "sql": SQL_STG},
    {"modelo": "entregas_mart", "relacao": "mart_cron.fct_entregas", "sql": SQL_MART},
    {"modelo": "fct_banco_bi", "relacao": "stg_pl.fct_banco_bi", "sql": SQL_BANCO_BI},
    {"modelo": "quebrado", "relacao": "mart_cron.nada", "sql": "isto não é sql ((("},
]

FONTES = {
    "sheets": [
        {"nome": "mk1", "spreadsheet_id": "ID-MK1", "schema": "raw_cron", "prefixo": "mk1_",
         "abas": [{"aba": "00 - ENTREGAS", "colunas": ["ENTREGA", "VALOR", "Nº EAP"]}]},
        {"nome": "mk2", "spreadsheet_id": "ID-MK2", "schema": "raw_cron", "prefixo": "mk2_", "abas": ["00 - ENTREGAS"]},
        {"nome": "ana", "spreadsheet_id": "ID-ANA", "schema": "public", "prefixo": "ana_",
         "abas": [{"aba": "BANCO_BI", "colunas": ["Entrega", "HORAS"]}]},
    ],
    "flowup": {"schema": "raw_fu", "prefixo": "fct_", "tabelas": ["tasks"]},
}

COPIAS = [
    {"modelo": "planilhas_raw", "de": "public", "para": "raw_pl"},
    {"modelo": "planilhas_mart", "de": "stg_pl", "para": "mart_pl"},
    {"modelo": "flowup_mart", "de": "raw_fu", "para": "mart_fu"},
]

CONSUMIDORES = {
    "planilha_gestao": {
        "spreadsheet_id": "ID-GESTAO", "dag": "sheets_planilha_gestao",
        "abas": {"BANCO_ENTREGAS_BI": ["mart_cron", "fct_entregas"], "Banco_Alocacao": ["mart_pl", "fct_banco_bi"]},
        "mapa_manual": {"Banco_Alocacao": {"NOME": "colaborador_planilha"}},
        "cabecalhos": {"BANCO_ENTREGAS_BI": ["ENTREGA", "VALOR", "OUTRA"]},
    },
    "powerbi": [
        {"dataset": "[APP] Gestão", "tabela": "Banco - Entregas", "le": "planilha_gestao/BANCO_ENTREGAS_BI",
         "colunas": ["ENTREGA", "VALOR"]},
    ],
    "powerbi_direto": {"schemas": ["mart_fu"]},
}


def grafo():
    return linhagem.montar(INVENTARIO, MODELOS, FONTES, COPIAS, CONSUMIDORES)


G = grafo()


def ids(nos):
    return {n["id"] for n in nos}


class ColunaDoModelo(unittest.TestCase):
    def test_coluna_do_union_vem_so_das_tabelas_que_a_tem(self):
        r = linhagem.colunas_do_modelo(SQL_STG, INVENTARIO["stg_cron.fct_entregas"], INVENTARIO)
        self.assertEqual({(t, c) for t, c, _ in r["colunas"]["VALOR"]}, {("raw_cron.mk1_00___ENTREGAS", "VALOR")})
        self.assertEqual({(t, c) for t, c, _ in r["colunas"]["ENTREGA"]},
                         {("raw_cron.mk1_00___ENTREGAS", "ENTREGA"), ("raw_cron.mk2_00___ENTREGAS", "ENTREGA")})
        self.assertEqual(r["tabelas"], {"raw_cron.mk1_00___ENTREGAS", "raw_cron.mk2_00___ENTREGAS"})

    def test_cast_e_direto_e_case_e_transformado(self):
        r = linhagem.colunas_do_modelo(SQL_STG, INVENTARIO["stg_cron.fct_entregas"], INVENTARIO)
        self.assertEqual({k for _, _, k in r["colunas"]["ENTREGA"]}, {"direta"})
        self.assertEqual({k for _, _, k in r["colunas"]["VALOR"]}, {"transformada"})

    def test_cte_lateral_e_join_chegam_na_tabela_fisica(self):
        r = linhagem.colunas_do_modelo(SQL_BANCO_BI, INVENTARIO["stg_pl.fct_banco_bi"], INVENTARIO)
        self.assertEqual({(t, c) for t, c, _ in r["colunas"]["DATA_DE_CONCLUSAO"]}, {("mart_cron.fct_entregas", "DATA_DE_CONCLUSAO")})
        self.assertEqual({(t, c) for t, c, _ in r["colunas"]["HORAS"]}, {("raw_pl.ana_BANCO_BI", "HORAS")})
        self.assertIn("raw_pl.ana_BANCO_BI", r["tabelas"])
        self.assertIn("mart_cron.fct_entregas", r["tabelas"])
        # colaborador_planilha vem do nome da tabela (tabela_origem é literal): sem coluna física de origem
        self.assertEqual(r["colunas"]["colaborador_planilha"], [])


class Grafo(unittest.TestCase):
    def test_fonte_do_claudebyte_ate_a_celula_de_cabecalho(self):
        q = linhagem.consultar(G, "stg_cron.fct_entregas", "VALOR", "tras")
        fontes = [c for c in q["colunas"] if c["no"].startswith("fonte:")]
        self.assertEqual([(c["no"], c["coluna"]) for c in fontes], [("fonte:sheets:mk1/00 - ENTREGAS", "VALOR")])
        no = q["nos"]["fonte:sheets:mk1/00 - ENTREGAS"]
        self.assertEqual(no["url"], "https://docs.google.com/spreadsheets/d/ID-MK1/edit")
        self.assertEqual(no["tipo"], "fonte")

    def test_cabecalho_com_acento_casa_com_o_nome_do_airbyte(self):
        no = G["nos"]["fonte:sheets:mk1/00 - ENTREGAS"]
        self.assertIn("Nº EAP", no["colunas"])
        self.assertIn(["fonte:sheets:mk1/00 - ENTREGAS", "Nº EAP", "raw_cron.mk1_00___ENTREGAS", "No_EAP"],
                      [c[:4] for c in G["arestas_coluna"]])

    def test_aba_sem_catalogo_de_colunas_fica_inferida(self):
        q = linhagem.consultar(G, "raw_cron.mk2_00___ENTREGAS", "ENTREGA", "tras")
        f = [c for c in q["colunas"] if c["no"].startswith("fonte:")]
        self.assertEqual(len(f), 1)
        self.assertFalse(f[0]["exata"])

    def test_coluna_para_frente_ate_power_bi(self):
        q = linhagem.consultar(G, "raw_cron.mk1_00___ENTREGAS", "VALOR", "frente")
        alcance = {(c["no"], c["coluna"]) for c in q["colunas"]}
        self.assertIn(("stg_cron.fct_entregas", "VALOR"), alcance)
        self.assertIn(("mart_cron.fct_entregas", "VALOR"), alcance)
        self.assertIn(("consumidor:planilha_gestao/BANCO_ENTREGAS_BI", "VALOR"), alcance)
        self.assertIn(("consumidor:powerbi/[APP] Gestão/Banco - Entregas", "VALOR"), alcance)
        # e não vaza para a coluna vizinha
        self.assertNotIn(("mart_cron.fct_entregas", "ENTREGA"), alcance)

    def test_banco_bi_volta_ate_a_planilha_da_pessoa(self):
        q = linhagem.consultar(G, "mart_pl.fct_banco_bi", "HORAS", "tras")
        alcance = [(c["no"], c["coluna"]) for c in q["colunas"]]
        for passo in [("stg_pl.fct_banco_bi", "HORAS"), ("raw_pl.ana_BANCO_BI", "HORAS"), ("public.ana_BANCO_BI", "HORAS"),
                      ("fonte:sheets:ana/BANCO_BI", "HORAS")]:
            self.assertIn(passo, alcance)

    def test_tabela_sem_coluna_traz_a_linhagem_inteira_da_tabela(self):
        q = linhagem.consultar(G, "mart_cron.fct_entregas")
        self.assertEqual(q["nivel"], "tabela")
        self.assertTrue({"stg_cron.fct_entregas", "raw_cron.mk1_00___ENTREGAS", "fonte:sheets:mk1/00 - ENTREGAS",
                         "stg_pl.fct_banco_bi", "consumidor:planilha_gestao/BANCO_ENTREGAS_BI",
                         "consumidor:powerbi/[APP] Gestão/Banco - Entregas"} <= set(q["nos"]))
        para_tras = linhagem.consultar(G, "mart_cron.fct_entregas", direcao="tras")
        self.assertNotIn("consumidor:planilha_gestao/BANCO_ENTREGAS_BI", para_tras["nos"])
        self.assertIn("fonte:sheets:mk2/00 - ENTREGAS", para_tras["nos"])

    def test_aresta_de_tabela_diz_por_qual_modelo_e_se_e_exata(self):
        a = {(x["de"], x["para"]): x for x in G["arestas"]}
        self.assertEqual(a[("raw_cron.mk1_00___ENTREGAS", "stg_cron.fct_entregas")]["por"], "entregas_stg")
        self.assertTrue(a[("raw_cron.mk1_00___ENTREGAS", "stg_cron.fct_entregas")]["exata"])
        self.assertEqual(a[("public.ana_BANCO_BI", "raw_pl.ana_BANCO_BI")]["por"], "planilhas_raw")
        self.assertFalse(a[("mart_fu.fct_tasks", "consumidor:powerbi_direto")]["exata"])

    def test_cabecalho_da_planilha_de_gestao_pela_regra_da_dag(self):
        cols = {(c[0], c[1], c[2], c[3]) for c in G["arestas_coluna"]}
        self.assertIn(("mart_pl.fct_banco_bi", "colaborador_planilha", "consumidor:planilha_gestao/Banco_Alocacao", "NOME"), cols)
        self.assertNotIn("OUTRA", [c[3] for c in G["arestas_coluna"] if c[0] == "mart_cron.fct_entregas"])

    def test_modelo_que_nao_parseia_vira_aviso_e_nao_derruba(self):
        self.assertTrue(any("quebrado" in a for a in G["avisos"]))

    def test_tabelas_parecidas_ganham_o_mesmo_grupo(self):
        self.assertEqual(G["nos"]["raw_cron.mk1_00___ENTREGAS"]["grupo"], G["nos"]["raw_cron.mk2_00___ENTREGAS"]["grupo"])
        self.assertEqual(G["nos"]["raw_cron.mk1_00___ENTREGAS"]["grupo"], "raw_cron.mkXXX_00___ENTREGAS")
        self.assertEqual(linhagem.grupo_de("fonte:sheets:ana_lima/BANCO_BI"), "fonte:sheets:<pessoa>/BANCO_BI")
        self.assertEqual(linhagem.grupo_de("public.ana_lima_BANCO_BI"), "public.<pessoa>_BANCO_BI")

    def test_nome_parcial_sem_schema_acha_a_tabela_ou_lista_candidatas(self):
        self.assertEqual(linhagem.consultar(G, "fct_tasks", direcao="tras")["tabela"], None)
        self.assertEqual(set(linhagem.consultar(G, "fct_tasks")["candidatas"]), {"raw_fu.fct_tasks", "mart_fu.fct_tasks"})
        self.assertEqual(linhagem.consultar(G, "mart_fu.fct_tasks")["tabela"], "mart_fu.fct_tasks")

    def test_coluna_que_nao_existe_e_recusada_com_as_colunas_da_tabela(self):
        with self.assertRaises(linhagem.ErroLinhagem) as e:
            linhagem.consultar(G, "mart_fu.fct_tasks", "nao_existe")
        self.assertIn("titulo", str(e.exception))


if __name__ == "__main__":
    unittest.main()
