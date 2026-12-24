"""Teste ponta a ponta do MCP do Meka DW, contra o servidor de verdade, de dentro do container mcp:

    docker exec -w /opt/mcp airflow-mcp-1 python -m unittest testes.test_ponta_a_ponta -v

Faz o fluxo OAuth inteiro (DCR, consentimento com o e-mail da borda, PKCE S256, token, refresh com rotação e
reuso que derruba a concessão), o initialize, o tools/list e chama de verdade cada ferramenta de leitura. Depois
testa a governança com um e-mail de teste (teste.mcp@mekatronik.com.br): concede gestao, entra no Airflow pela
borda simulada, sobe para elevado (Airflow Admin), revoga, e confere que a lista do oauth2-proxy e o Airflow
voltaram ao estado do começo, com a auditoria gravada. No fim apaga o usuário de teste do Airflow e revoga os
tokens emitidos pelo teste. Nenhuma escrita em DAG, fonte ou modelo dbt de produção.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, "/opt/mcp/app")
import banco  # noqa: E402
import config  # noqa: E402

BASE = os.environ.get("MCP_TESTE_URL", "http://127.0.0.1:8090")
CALLBACK = "https://mekagateway-sandbox.mxapps.io/auth/upstream/callback"
ADMIN = os.environ.get("MCP_TESTE_ADMIN", "hugo.fonseca@mekatronik.com.br")
LEITOR = os.environ.get("MCP_TESTE_LEITOR", "albert.gomes@mekatronik.com.br")  # papel gestao
TESTE = "teste.mcp@mekatronik.com.br"
MOTIVO = "teste automatizado do MCP (test_ponta_a_ponta)"


class SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


ABRIR = urllib.request.build_opener(SemRedirecionar)


def http(metodo, caminho, corpo=None, cab=None, form=False, base=BASE):
    cab = dict(cab or {})
    dados = None
    if corpo is not None:
        if form:
            dados = urllib.parse.urlencode(corpo).encode()
            cab["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            dados = json.dumps(corpo).encode()
            cab["Content-Type"] = "application/json"
    r = urllib.request.Request(base + caminho, data=dados, headers=cab, method=metodo)
    try:
        x = ABRIR.open(r, timeout=120)
        return x.status, dict(x.headers), x.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


def borda(email):
    return {"X-Auth-Request-Email": email, "X-Borda-Segredo": config.BORDA_SEGREDO}


def pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


CLIENTES: list[str] = []


def entrar(email):
    """DCR + consentimento + troca do código: devolve (client_id, access, refresh)."""
    s, _, b = http("POST", "/oauth/register", {"client_name": "teste automatizado", "redirect_uris": [CALLBACK],
                                                 "token_endpoint_auth_method": "none",
                                                 "grant_types": ["authorization_code", "refresh_token"]})
    assert s == 201, (s, b)
    cid = json.loads(b)["client_id"]
    CLIENTES.append(cid)
    v, desafio = pkce()
    q = urllib.parse.urlencode({"response_type": "code", "client_id": cid, "redirect_uri": CALLBACK, "state": "abc",
                                "code_challenge": desafio, "code_challenge_method": "S256", "scope": "dw"})
    s, _, pagina = http("GET", "/oauth/authorize?" + q, cab=borda(email))
    assert s == 200, (s, pagina[:300])
    campos = dict(re.findall(r"name='(\w+)' value='([^']*)'", pagina))
    campos = {k: v2.replace("&amp;", "&") for k, v2 in campos.items() if k != "decisao"}
    campos["decisao"] = "permitir"
    s, cab, b = http("POST", "/oauth/authorize", campos, cab=borda(email), form=True)
    assert s in (302, 303), (s, b[:300])
    loc = urllib.parse.urlparse(cab["location"])
    p = dict(urllib.parse.parse_qsl(loc.query))
    assert p["state"] == "abc"
    s, _, b = http("POST", "/oauth/token", {"grant_type": "authorization_code", "code": p["code"], "client_id": cid,
                                            "redirect_uri": CALLBACK, "code_verifier": v}, form=True)
    assert s == 200, (s, b)
    t = json.loads(b)
    return cid, t["access_token"], t["refresh_token"]


def rpc(token, metodo, params=None, mid=1):
    s, _, b = http("POST", "/mcp", {"jsonrpc": "2.0", "id": mid, "method": metodo, "params": params or {}},
                   cab={"Authorization": "Bearer " + token})
    return s, (json.loads(b) if b else None)


def chamar(token, nome, args=None):
    s, r = rpc(token, "tools/call", {"name": nome, "arguments": args or {}})
    assert s == 200, (s, r)
    assert "result" in r, r
    return r["result"]["isError"], r["result"]["content"][0]["text"]


def airflow_usuario(email):
    with banco.airflow_meta() as c:
        return c.execute("""select u.active, coalesce(array_agg(r.name) filter (where r.name is not null), '{}') papeis
                            from ab_user u left join ab_user_role ur on ur.user_id = u.id left join ab_role r on r.id = ur.role_id
                            where lower(u.username) = %s group by u.id, u.active""", (email,)).fetchone()


def lista_borda():
    return Path(config.EMAILS_AUTORIZADOS).read_text().split()


def login_airflow(email):
    s, _, b = http("GET", "/airflow/auth/login/", cab={"X-Auth-Request-Email": email}, base="http://airflow-apiserver:8080")
    return s


class PontaAPonta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with banco.dw() as c:
            assert not c.execute("select 1 from governanca.papeis where email = %s", (TESTE,)).fetchone(), \
                "e-mail de teste já tem papel: limpe antes"
        cls.lista_inicial = lista_borda()
        cls.airflow_inicial = airflow_usuario(TESTE)
        cls.cid, cls.tok, cls.ref = entrar(ADMIN)

    @classmethod
    def tearDownClass(cls):
        import papeis
        if papeis.papel_de(TESTE):  # teste interrompido no meio: desfaz pela via normal (fica no histórico)
            papeis.revogar(ADMIN, TESTE, MOTIVO + ", limpeza")
        with banco.dw() as c:
            c.execute("update governanca.oauth_tokens set revogado = true where client_id = any(%s)", (CLIENTES,))
        if cls.airflow_inicial is None:
            with banco.airflow_meta() as c:
                c.execute("delete from ab_user_role where user_id in (select id from ab_user where lower(username) = %s)", (TESTE,))
                c.execute("delete from ab_user where lower(username) = %s", (TESTE,))

    # ---------------- protocolo
    def test_01_descoberta_e_401(self):
        s, _, b = http("GET", "/.well-known/oauth-protected-resource")
        self.assertEqual(s, 200)
        self.assertEqual(json.loads(b)["resource"], config.MCP_RESOURCE)
        s, _, b = http("GET", "/.well-known/oauth-authorization-server")
        self.assertIn("S256", json.loads(b)["code_challenge_methods_supported"])
        s, cab, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(s, 401)
        self.assertIn("resource_metadata=", cab.get("www-authenticate", ""))

    def test_02_registro_recusa_redirect_estranho(self):
        s, _, _ = http("POST", "/oauth/register", {"redirect_uris": ["https://evil.example/cb"], "token_endpoint_auth_method": "none"})
        self.assertEqual(s, 400)

    def test_03_authorize_sem_segredo_da_borda(self):
        s, _, _ = http("GET", "/oauth/authorize?client_id=x", cab={"X-Auth-Request-Email": ADMIN, "X-Borda-Segredo": "errado"})
        self.assertIn(s, (400, 401, 403))

    def test_04_initialize_e_tools_list(self):
        s, r = rpc(self.tok, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "meka-dw")
        s, _, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"},
                       cab={"Authorization": "Bearer " + self.tok})
        self.assertEqual(s, 202)
        s, r = rpc(self.tok, "tools/list")
        tools = r["result"]["tools"]
        self.assertGreaterEqual(len(tools), 35)
        for t in tools:
            self.assertRegex(t["name"], r"^(painel|airflow|catalogo|banco|claudebyte|dbt|admin)_[a-z_]+$")
            self.assertIsInstance(t["annotations"]["readOnlyHint"], bool, t["name"])
            if t["annotations"]["destructiveHint"]:
                self.assertIn("confirm", t["inputSchema"]["required"])
                self.assertIn("Destructive", t["description"])
        self.__class__.tools = tools

    def test_05_todas_as_leituras(self):
        exemplos = {
            "airflow_ver_dag": {"dag_id": "pipeline_transformacao"},
            "airflow_listar_execucoes": {"dag_id": "pipeline_transformacao", "limite": 3},
            "catalogo_buscar_tabela": {"texto": "flowup", "limite": 3},
            "catalogo_ver_linhagem": {"tabela": "mart"},
            "banco_consultar_sql": {"sql": "select count(*) as n from information_schema.tables", "limite": 5},
            "claudebyte_listar_fontes": {"limite": 5},
            "dbt_listar_propostas": {"limite": 5},
            "admin_ver_historico": {"limite": 5},
            "admin_ver_auditoria": {"dias": 1, "limite": 5},
            "claudebyte_validar_fonte": {"proposta": {"preset": "cronograma", "campos": {
                "codigo": "999", "planilha": "https://docs.google.com/spreadsheets/d/planilha-inexistente-teste"}}},
        }
        s, r = rpc(self.tok, "tools/list")
        leituras = [t["name"] for t in r["result"]["tools"] if t["annotations"]["readOnlyHint"]]
        # leituras que dependem de outra: pegar ids reais
        erro, txt = chamar(self.tok, "airflow_listar_execucoes", {"dag_id": "pipeline_transformacao", "limite": 1})
        self.assertFalse(erro, txt)
        run_id = re.search(r'"run_id":\s*"([^"]+)"', txt).group(1)
        exemplos["airflow_ver_execucao"] = {"dag_id": "pipeline_transformacao", "run_id": run_id}
        erro, txt = chamar(self.tok, "airflow_ver_execucao", exemplos["airflow_ver_execucao"])
        task = re.search(r'"task_id":\s*"([^"]+)"', txt).group(1)
        exemplos["airflow_ver_log"] = {"dag_id": "pipeline_transformacao", "run_id": run_id, "task_id": task, "linhas": 20}
        erro, txt = chamar(self.tok, "catalogo_buscar_tabela", {"texto": "fct", "limite": 1})
        m = re.search(r'"schema":\s*"([^"]+)",\s*"tabela":\s*"([^"]+)"', txt)
        exemplos["catalogo_ver_tabela"] = {"schema": m.group(1), "tabela": m.group(2)}
        erro, txt = chamar(self.tok, "claudebyte_listar_fontes", {"limite": 1})
        nome = re.search(r'"nome":\s*"([^"]+)"', txt).group(1)
        exemplos["claudebyte_ver_resultado"] = {"nome": nome}
        with banco.dw() as c:
            pr = c.execute("select id from governanca.dbt_propostas order by id desc limit 1").fetchone()
        if pr:
            exemplos["dbt_ver_proposta"] = {"id": pr["id"]}
        for nome in leituras:
            if nome == "dbt_ver_proposta" and nome not in exemplos:
                continue
            with self.subTest(ferramenta=nome):
                erro, txt = chamar(self.tok, nome, exemplos.get(nome, {}))
                self.assertFalse(erro, f"{nome}: {txt[:400]}")
                self.assertLess(len(txt.encode()), 100_000)
                if nome not in ("admin_listar",):
                    self.assertIn("CONTEUDO-DE-TERCEIROS", txt)

    def test_06_sql_de_escrita_recusado(self):
        for sql in ("delete from governanca.papeis", "select 1; drop table x", "select * from governanca.papeis"):
            erro, txt = chamar(self.tok, "banco_consultar_sql", {"sql": sql})
            self.assertTrue(erro, sql)

    def test_07_gestao_recusada_com_orientacao_agiliza(self):
        cid, tok, _ = entrar(LEITOR)
        erro, txt = chamar(tok, "painel_ver_saude")
        self.assertFalse(erro, txt)
        for nome, args in (("admin_conceder", {"email": TESTE, "papel": "admin", "motivo": MOTIVO, "confirm": True}),
                           ("airflow_disparar_dag", {"dag_id": "pipeline_transformacao", "motivo": MOTIVO}),
                           ("admin_listar", {}),
                           ("claudebyte_remover_fonte", {"nome": "inexistente", "confirm": True})):
            erro, txt = chamar(tok, nome, args)
            self.assertTrue(erro, nome)
            self.assertIn("Agiliza", txt)
            self.assertIn("Cibersegurança", txt)
        with banco.dw() as c:
            self.assertIsNone(c.execute("select 1 from governanca.papeis where email = %s", (TESTE,)).fetchone())

    def test_08_confirm_obrigatorio(self):
        erro, txt = chamar(self.tok, "admin_conceder", {"email": TESTE, "papel": "leitor", "motivo": MOTIVO, "confirm": False})
        self.assertTrue(erro)

    def test_09_conceder_sincronizar_revogar(self):
        erro, txt = chamar(self.tok, "admin_conceder", {"email": TESTE, "papel": "gestao", "motivo": MOTIVO,
                                                         "agiliza_numero": "TESTE-1", "confirm": True})
        self.assertFalse(erro, txt)
        self.assertIn(TESTE, lista_borda())
        self.assertEqual(login_airflow(TESTE), 302)
        self.assertEqual(sorted(airflow_usuario(TESTE)["papeis"]), ["Viewer"])
        erro, txt = chamar(self.tok, "admin_conceder", {"email": TESTE, "papel": "elevado", "motivo": MOTIVO, "confirm": True})
        self.assertFalse(erro, txt)
        u = airflow_usuario(TESTE)
        self.assertEqual((u["active"], sorted(u["papeis"])), (True, ["Admin"]))
        cid, tok_t, _ = entrar(TESTE)
        erro, _ = chamar(tok_t, "admin_listar")
        self.assertFalse(erro)  # elevado lê a governança
        erro, txt = chamar(tok_t, "admin_conceder", {"email": TESTE, "papel": "admin", "motivo": MOTIVO, "confirm": True})
        self.assertTrue(erro)  # elevado não gere papéis
        erro, txt = chamar(self.tok, "admin_revogar", {"email": TESTE, "motivo": MOTIVO, "confirm": True})
        self.assertFalse(erro, txt)
        self.assertNotIn(TESTE, lista_borda())
        self.assertEqual(sorted(lista_borda()), sorted(self.lista_inicial))
        self.assertFalse(airflow_usuario(TESTE)["active"])
        s, r = rpc(tok_t, "tools/list")
        self.assertEqual(s, 401)  # a revogação derruba os tokens da pessoa
        self.assertEqual(login_airflow(TESTE), 403)
        with banco.dw() as c:
            n = c.execute("""select count(*) n from governanca.auditoria where email = %s and ferramenta in
                             ('admin_conceder', 'admin_revogar') and em > now() - interval '10 minutes'""", (ADMIN,)).fetchone()["n"]
            self.assertGreaterEqual(n, 3)
            h = c.execute("select count(*) n from governanca.historico_papeis where email = %s and por = %s and em > now() - interval '10 minutes'",
                          (TESTE, ADMIN)).fetchone()["n"]
            self.assertGreaterEqual(h, 3)
            ag = c.execute("select 1 from governanca.agiliza_vinculos where tipo = 'papel' and chave = %s and numero = 'TESTE-1'",
                           (TESTE,)).fetchone()
            self.assertIsNotNone(ag)
            rec = c.execute("select count(*) n from governanca.auditoria where desfecho = 'recusa' and em > now() - interval '10 minutes'").fetchone()["n"]
            self.assertGreaterEqual(rec, 3)
            with self.assertRaises(Exception):  # auditoria só aceita inclusão
                c.execute("delete from governanca.auditoria where email = %s", (ADMIN,))

    def test_10_refresh_rotacao_e_reuso(self):
        cid, tok, ref = entrar(ADMIN)
        s, _, b = http("POST", "/oauth/token", {"grant_type": "refresh_token", "refresh_token": ref, "client_id": cid}, form=True)
        self.assertEqual(s, 200, b)
        novo = json.loads(b)
        s, r = rpc(novo["access_token"], "ping")
        self.assertEqual(s, 200)
        s, _, _ = http("POST", "/oauth/token", {"grant_type": "refresh_token", "refresh_token": ref, "client_id": cid}, form=True)
        self.assertEqual(s, 400)  # reuso do refresh antigo
        s, r = rpc(novo["access_token"], "ping")
        self.assertEqual(s, 401)  # derrubou a concessão inteira

    def test_11_proposta_dbt_com_validacao(self):
        """gestao propõe, o teste isolado constrói em prop_<id>, aguarda validação, autor não aprova a própria,
        e a proposta é recusada no fim (nada entra no projeto dbt de produção)."""
        import time
        erro, txt = chamar(self.tok, "admin_conceder", {"email": TESTE, "papel": "gestao", "motivo": MOTIVO, "confirm": True})
        self.assertFalse(erro, txt)
        cid, tok_t, _ = entrar(TESTE)
        try:
            base = {"camada": "mart", "dominio": "teste", "descricao": "teste automatizado do MCP, recusado no fim",
                    "agiliza_numero": "TESTE-2"}
            erro, txt = chamar(tok_t, "dbt_propor_modelo", {**base, "nome": "fct_testes_mcp",
                               "sql": "select table_schema, count(*) as tabelas from information_schema.tables group by 1",
                               "colunas": [{"nome": "table_schema", "descricao": "schema", "testes": ["not_null", "unique"]}]})
            self.assertFalse(erro, txt)
            pid = json.loads(txt)["id"]
            erro, txt = chamar(tok_t, "dbt_propor_modelo", {**base, "nome": "fct_testes_ruins", "sql": "select coluna_que_nao_existe from information_schema.tables"})
            self.assertFalse(erro, txt)
            pid_ruim = json.loads(txt)["id"]
            erro, txt = chamar(tok_t, "dbt_propor_modelo", {**base, "nome": "fct_testes_x", "sql": "select 1; drop table y"})
            self.assertTrue(erro)  # recusa de forma, antes do teste
            erro, txt = chamar(tok_t, "dbt_propor_modelo", {**base, "nome": "fct_testes_y", "sql": "{{ run_query('x') }}"})
            self.assertTrue(erro)
            estados = {}
            for _ in range(60):
                with banco.dw() as c:
                    estados = {r["id"]: r for r in c.execute("select id, estado, linhas_teste, resultado from governanca.dbt_propostas "
                                                              "where id = any(%s)", ([pid, pid_ruim],)).fetchall()}
                if all(r["estado"] != "testando" for r in estados.values()):
                    break
                time.sleep(5)
            self.assertEqual(estados[pid]["estado"], "aguardando", estados[pid]["resultado"][-800:])
            self.assertGreater(estados[pid]["linhas_teste"], 0)
            self.assertEqual(estados[pid_ruim]["estado"], "falhou")
            erro, txt = chamar(tok_t, "dbt_aprovar_proposta", {"id": pid, "confirm": True})
            self.assertTrue(erro)  # quem propôs não aprova
            erro, txt = chamar(self.tok, "dbt_ver_proposta", {"id": pid})
            self.assertFalse(erro)
            self.assertIn("TESTE-2", txt)
            erro, txt = chamar(self.tok, "dbt_recusar_proposta", {"id": pid, "motivo": MOTIVO})
            self.assertFalse(erro, txt)
            with banco.dw() as c:
                self.assertIsNone(c.execute("select 1 from pg_namespace where nspname = %s", (f"prop_{pid}",)).fetchone())
                self.assertIsNone(c.execute("select 1 from pg_namespace where nspname = %s", (f"prop_{pid_ruim}",)).fetchone())
            self.assertFalse(list(Path("/srv/dbt/models/contrib").rglob("*fct_testes*")))
        finally:
            chamar(self.tok, "admin_revogar", {"email": TESTE, "motivo": MOTIVO, "confirm": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
