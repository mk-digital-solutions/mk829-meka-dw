"""Regras da governança num banco descartável (mcp_teste, criado e apagado pelo teste no dw-db):

    docker exec -w /opt/mcp airflow-mcp-1 python -m unittest testes.test_governanca -v

Última conta admin (não se revoga nem se rebaixa), só admin gere papéis, semente só com a tabela vazia, lista da
borda nunca esvaziada, auditoria só de inclusão, regra de validação das propostas e quem aprova, catálogo de
ferramentas (readOnlyHint, confirm nas destrutivas, matriz de permissão) e as checagens de SQL.
"""
from __future__ import annotations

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
