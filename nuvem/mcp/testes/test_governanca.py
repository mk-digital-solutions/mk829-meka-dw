"""Regras da governança num banco descartável (mcp_teste, criado e apagado pelo teste no dw-db):

    docker exec -w /opt/mcp airflow-mcp-1 python -m unittest testes.test_governanca -v

Última conta admin (não se revoga nem se rebaixa), só admin gere papéis, semente só com a tabela vazia, lista da
borda nunca esvaziada, auditoria só de inclusão, regra de validação das propostas e quem aprova, catálogo de
ferramentas (readOnlyHint, confirm nas destrutivas, matriz de permissão) e as checagens de SQL.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import logging

import psycopg

logging.disable(logging.CRITICAL)  # as falhas de sincronização com o Airflow são esperadas aqui

DSN_ADMIN = os.environ["DW_PG_DSN"]
BASE_TESTE = "mcp_teste"
TMP = Path(tempfile.mkdtemp(prefix="mcp-teste-"))
os.environ["DW_PG_DSN"] = DSN_ADMIN.rsplit("/", 1)[0] + "/" + BASE_TESTE
os.environ["MCP_EMAILS_AUTORIZADOS"] = str(TMP / "emails")
os.environ["MCP_SEMENTE_EMAILS"] = str(TMP / "semente")
os.environ["AIRFLOW__DATABASE__SQL_ALCHEMY_CONN"] = "postgresql://ninguem@127.0.0.1:1/nada"  # Airflow fora do teste
os.environ["MCP_TESTE"] = "1"
os.environ["MCP_LINHAGEM_JSON"] = str(TMP / "linhagem.json")
(TMP / "linhagem.json").write_text(json.dumps({
    "gerado_em": "24/12/2026 22:00", "avisos": [],
    "nos": {
        "fonte:sheets:mk1/00 - ENTREGAS": {"id": "fonte:sheets:mk1/00 - ENTREGAS", "tipo": "fonte", "rotulo": "Planilha mk1",
                                           "grupo": "fonte:sheets:mkXXX/00 - ENTREGAS", "colunas": ["VALOR"],
                                           "url": "https://docs.google.com/spreadsheets/d/X/edit"},
        "raw_c.mk1_e": {"id": "raw_c.mk1_e", "tipo": "raw", "rotulo": "raw_c.mk1_e", "grupo": "raw_c.mkXXX_e", "colunas": ["VALOR"]},
        "mart_c.e": {"id": "mart_c.e", "tipo": "mart", "rotulo": "mart_c.e", "grupo": "mart_c.e", "colunas": ["VALOR", "OUTRA"]},
        "consumidor:powerbi/G/E": {"id": "consumidor:powerbi/G/E", "tipo": "consumidor", "rotulo": "Power BI", "grupo": "x",
                                   "colunas": ["VALOR"]}},
    "arestas": [{"de": "fonte:sheets:mk1/00 - ENTREGAS", "para": "raw_c.mk1_e", "por": "claudebyte_sheets", "exata": True},
                {"de": "raw_c.mk1_e", "para": "mart_c.e", "por": "entregas_mart", "exata": True},
                {"de": "mart_c.e", "para": "consumidor:powerbi/G/E", "por": "Power BI", "exata": False}],
    "arestas_coluna": [["fonte:sheets:mk1/00 - ENTREGAS", "VALOR", "raw_c.mk1_e", "VALOR", "direta", True],
                       ["raw_c.mk1_e", "VALOR", "mart_c.e", "VALOR", "transformada", True],
                       ["mart_c.e", "VALOR", "consumidor:powerbi/G/E", "VALOR", "direta", False]]}))
(TMP / "semente").write_text("# teste\nunico.admin@mekatronik.com.br admin dataops\nleitor.um@mekatronik.com.br leitor\n"
                             "gestao.um@mekatronik.com.br gestao\nelevado.um@mekatronik.com.br elevado dataops\n")
sys.path.insert(0, "/opt/mcp/app")

A, L, G, E = ("unico.admin@mekatronik.com.br", "leitor.um@mekatronik.com.br", "gestao.um@mekatronik.com.br",
              "elevado.um@mekatronik.com.br")


def setUpModule():
    with psycopg.connect(DSN_ADMIN, autocommit=True) as c:
        c.execute(f"drop database if exists {BASE_TESTE}")
        c.execute(f"create database {BASE_TESTE}")
    global banco, papeis, ferramentas, contrib
    import banco, papeis, ferramentas, contrib  # noqa: E401
    banco.migrar()
    assert papeis.semear() == 4


def tearDownModule():
    with psycopg.connect(DSN_ADMIN, autocommit=True) as c:
        c.execute(f"drop database if exists {BASE_TESTE} with (force)")


class Governanca(unittest.TestCase):
    def test_semente_so_uma_vez_e_lista(self):
        self.assertEqual(papeis.semear(), 0)
        papeis.sincronizar()
        self.assertEqual(sorted((TMP / "emails").read_text().split()), sorted([A, L, G, E]))

    def test_ultimo_admin(self):
        with self.assertRaises(papeis.Recusa):
            papeis.revogar(A, A, "tentativa de teste")
        with self.assertRaises(papeis.Recusa):
            papeis.conceder(A, A, "elevado", "tentativa de teste")
        self.assertEqual(papeis.papel_de(A), "admin")

    def test_so_admin_gere_papeis_e_orienta_agiliza(self):
        for quem in (L, G, E):
            with self.assertRaises(papeis.Recusa) as r:
                papeis.conceder(quem, "novo@mekatronik.com.br", "admin", "tentativa de teste")
            self.assertIn("Agiliza", str(r.exception))

    def test_dominio_e_motivo(self):
        with self.assertRaises(papeis.Recusa):
            papeis.conceder(A, "fulano@gmail.com", "leitor", "motivo valido")
        with self.assertRaises(papeis.Recusa):
            papeis.conceder(A, "fulano@mekatronik.com.br", "leitor", "x")

    def test_segundo_admin_libera_rebaixar(self):
        papeis.conceder(A, "segundo.admin@mekatronik.com.br", "admin", "teste de rebaixamento")
        papeis.conceder(A, "segundo.admin@mekatronik.com.br", "leitor", "teste de rebaixamento")
        papeis.revogar(A, "segundo.admin@mekatronik.com.br", "teste de rebaixamento")
        self.assertIsNone(papeis.papel_de("segundo.admin@mekatronik.com.br"))

    def test_auditoria_so_inclusao(self):
        import auditoria
        auditoria.registrar(A, "painel_ver_saude", {"senha": "x"}, "ok", "", 1)
        with banco.dw() as c:
            r = c.execute("select argumentos from governanca.auditoria order by id desc limit 1").fetchone()
            self.assertNotEqual(r["argumentos"].get("senha"), "x")
            with self.assertRaises(psycopg.Error):
                c.execute("update governanca.auditoria set email = 'x'")

    def test_validacao_e_aprovadores(self):
        self.assertTrue(papeis.regra_validacao("gestao")["exige_validacao"])
        self.assertFalse(papeis.regra_validacao("elevado")["exige_validacao"])
        self.assertTrue(papeis.pode_aprovar(E, "gestao"))
        self.assertFalse(papeis.pode_aprovar(G, "gestao"))
        papeis.marcar_validador(A, G, True, "teste do validador")
        self.assertFalse(papeis.pode_aprovar(G, "gestao"))  # a regra ainda não inclui validador_gestao
        papeis.configurar_validacao(A, "gestao", True, ["admin", "elevado", "validador_gestao"], "teste do validador")
        self.assertTrue(papeis.pode_aprovar(G, "gestao"))
        papeis.configurar_validacao(A, "gestao", True, ["admin", "elevado"], "volta ao padrão")
        papeis.marcar_validador(A, G, False, "volta ao padrão")
        with self.assertRaises(papeis.Recusa):
            papeis.configurar_validacao(E, "gestao", False, ["admin"], "elevado não configura")

    def test_equipes(self):
        with self.assertRaises(papeis.Recusa):
            papeis.definir_equipes(A, G, ["dataops"], "gestao não entra em equipe")
        self.assertEqual(papeis.definir_equipes(A, E, ["ciberseguranca", "dataops"], "teste de equipe")["equipes"],
                         ["ciberseguranca", "dataops"])


class Catalogo(unittest.TestCase):
    def test_anotacoes(self):
        nomes = set()
        for t in ferramentas.TOOLS:
            self.assertNotIn(t["name"], nomes)
            nomes.add(t["name"])
            self.assertIsInstance(t["annotations"]["readOnlyHint"], bool)
            self.assertNotIn("\u2014", t["description"])  # sem travessão
            if t["annotations"]["destructiveHint"]:
                self.assertIn("confirm", t["inputSchema"]["required"])
                self.assertIn("Destructive", t["description"])
            if t["name"].startswith("admin_") and not t["annotations"]["readOnlyHint"]:
                self.assertEqual(ferramentas.PERMISSAO[t["name"]], {"admin"})
        self.assertTrue(all(ferramentas.PERMISSAO[n] >= {"admin"} for n in nomes))

    def test_matriz(self):
        P = ferramentas.PERMISSAO
        leituras = [t["name"] for t in ferramentas.TOOLS if t["annotations"]["readOnlyHint"]]
        escritas = [t["name"] for t in ferramentas.TOOLS if not t["annotations"]["readOnlyHint"]]
        self.assertFalse([n for n in escritas if "leitor" in P[n]])  # leitor nunca escreve
        self.assertEqual({n for n in escritas if "gestao" in P[n]},
                         {"claudebyte_cadastrar_fonte", "claudebyte_rodar_fonte", "dbt_propor_modelo",
                          "dbt_aprovar_proposta", "dbt_recusar_proposta"})
        self.assertTrue(all("elevado" in P[n] for n in escritas if not n.startswith("admin_") and n != "claudebyte_remover_fonte"))
        self.assertEqual(P["claudebyte_remover_fonte"], {"admin"})
        self.assertTrue(all("leitor" in P[n] for n in leituras if not n.startswith(("admin_", "claudebyte_validar", "claudebyte_ver_aud"))))

    def test_executar_recusa_com_agiliza(self):
        with self.assertRaises(papeis.Recusa) as r:
            ferramentas.executar(L, "airflow_disparar_dag", {"dag_id": "x", "motivo": "teste"})
        self.assertIn("elevado", str(r.exception))
        self.assertIn("Cibersegurança", str(r.exception))
        with self.assertRaises(papeis.Recusa) as r:
            ferramentas.executar("sem.papel@mekatronik.com.br", "painel_ver_saude", {})
        self.assertIn("Agiliza", str(r.exception))


class Linhagem(unittest.TestCase):
    def test_tool_aceita_coluna_e_direcao_e_e_leitura(self):
        t = next(t for t in ferramentas.TOOLS if t["name"] == "catalogo_ver_linhagem")
        self.assertTrue(t["annotations"]["readOnlyHint"])
        self.assertEqual(set(t["inputSchema"]["properties"]), {"tabela", "coluna", "direcao"})
        self.assertEqual(t["inputSchema"]["properties"]["direcao"]["enum"], ["tras", "frente", "ambas"])
        self.assertIn("leitor", ferramentas.PERMISSAO["catalogo_ver_linhagem"])

    def test_coluna_para_tras_chega_na_planilha(self):
        r = ferramentas.executar(L, "catalogo_ver_linhagem", {"tabela": "mart_c.e", "coluna": "VALOR", "direcao": "tras"})
        self.assertIn("fonte:sheets:mk1/00 - ENTREGAS", r)
        self.assertIn('"nivel":"coluna"', r)
        self.assertNotIn("consumidor:powerbi/G/E", r)

    def test_coluna_para_frente_diz_que_o_power_bi_e_inferido(self):
        r = ferramentas.executar(L, "catalogo_ver_linhagem", {"tabela": "raw_c.mk1_e", "coluna": "VALOR", "direcao": "frente"})
        corpo = json.loads(r.split(">>>\n", 1)[1].rsplit("\n<<<", 1)[0])
        pbi = next(c for c in corpo["colunas"] if c["no"] == "consumidor:powerbi/G/E")
        self.assertFalse(pbi["exata"])
        self.assertEqual(pbi["tipo"], "transformada")

    def test_sem_coluna_devolve_a_linhagem_da_tabela(self):
        r = ferramentas.executar(L, "catalogo_ver_linhagem", {"tabela": "mart_c.e"})
        self.assertIn('"nivel":"tabela"', r)
        self.assertIn("raw_c.mk1_e", r)
        self.assertIn("consumidor:powerbi/G/E", r)

    def test_nome_ambiguo_lista_candidatas_e_coluna_errada_recusa(self):
        r = ferramentas.executar(L, "catalogo_ver_linhagem", {"tabela": "e"})
        self.assertIn("candidatas", r)
        with self.assertRaises(papeis.Recusa) as e:
            ferramentas.executar(L, "catalogo_ver_linhagem", {"tabela": "mart_c.e", "coluna": "nada"})
        self.assertIn("OUTRA", str(e.exception))


class Checagens(unittest.TestCase):
    def test_sql_do_modelo(self):
        ok = contrib._checar_sql("select * from {{ source('flowup', 'tasks') }} join {{ ref('contrib_mart_x__fct_y') }} using (id);")
        self.assertFalse(ok.endswith(";"))
        for ruim in ("select 1; drop table x", "{{ run_query('drop') }}", "{% set x = 1 %} select 1",
                     "{{ ref('fct_tasks') }}", "update x set y = 1", "{{ config(pre_hook='x') }} select 1"):
            with self.assertRaises(papeis.Recusa, msg=ruim):
                contrib._checar_sql(ruim)

    def test_sql_de_consulta(self):
        for ruim in ("delete from x", "select 1; select 2", "with a as (delete from x returning *) select * from a",
                     "select pg_sleep(10)", "select set_config('a','b',false)"):
            with self.assertRaises(papeis.Recusa, msg=ruim):
                ferramentas.banco_consultar_sql(A, "admin", {"sql": ruim})


if __name__ == "__main__":
    unittest.main(verbosity=2)
