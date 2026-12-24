"""Testes da tela de cadastro do Claude-byte, pela fronteira pública: as rotas HTTP que a página chama.

Procedimento app-construir-com-testes (Meka Gateway): um ponto de teste só, a API da tela
(/api/...), com o e-mail que a borda põe em X-Auth-Request-Email. Simulação só na fronteira com o
mundo de fora: a API do Google (FakeGoogle), o DW (FakeBanco) e a extração (FakeExecutor). O fontes.yaml
é um arquivo de verdade, numa pasta temporária. Os valores esperados foram escritos à mão.

    cd nuvem/claudebyte && python -m unittest discover -s testes -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

FONTES = """\
# fontes de teste
sheets:
- nome: mk926
  spreadsheet_id: PLANILHA_DO_MK926_xxxxxxxxxxxxxxxxxxxx
  schema: raw_cronogramas
  prefixo: mk926_
  abas:
  - 00 - BANCO
  ativo: true
- nome: maria_lima
  spreadsheet_id: PLANILHA_DA_MARIA_xxxxxxxxxxxxxxxxxxxxx
  schema: public
  prefixo: maria_lima_
  abas:
  - BANCO_BI
flowup:
  schema: raw_flowup
  prefixo: fct_
  tabelas:
  - membro
odata:
- nome: agilizatronik
  schema: raw_agilizatronik
  tabela: fct_Meka_OData_Agilizatronik
"""

ID_930 = "PLANILHA_DO_MK930_xxxxxxxxxxxxxxxxxxxx"
ID_SEM_ACESSO = "PLANILHA_SEM_ACESSO_xxxxxxxxxxxxxxxxxx"
ID_ABA_TORTA = "PLANILHA_ABA_TORTA_xxxxxxxxxxxxxxxxxxx"
ID_MK_REPETIDO = "PLANILHA_MK_REPETIDO_xxxxxxxxxxxxxxxxx"
ID_MK_DE_OUTRO = "PLANILHA_MK_DE_OUTRO_xxxxxxxxxxxxxxxxx"
ID_DATA_RUIM = "PLANILHA_DATA_RUIM_xxxxxxxxxxxxxxxxxxx"
ID_JOAO = "PLANILHA_DO_JOAO_xxxxxxxxxxxxxxxxxxxxx"
ABAS = ["00 - ATIVIDADES", "00 - BANCO", "00 - ENTREGAS"]
DATAS_OK = [["1", "01/02/2026"], ["2", "02/02/2026"], ["3", "03/02/2026"], ["4", "04/02/2026"], ["5", "05/02/2026"]]


def _plan(titulo, abas, banco_mks, atividades=None):
    vals = {a: (["X"], [["1"]]) for a in abas}
    vals["00 - BANCO"] = (["%", "MK"], [["", m] for m in banco_mks])
    if atividades is not None:
        vals["00 - ATIVIDADES"] = (["CC", "DATA DE INÍCIO"], atividades)
    return {"titulo": titulo, "abas": abas, "valores": vals}


class FakeGoogle:
    planilhas = {
        ID_930: _plan("Cronograma MK930 - Projeto X", ABAS, ["MK930", "MK931"], DATAS_OK),
        ID_ABA_TORTA: _plan("MK932", ["00 - ATIVIDADES", "00 - banco ", "00 - ENTREGAS"], ["MK932"]),
        ID_MK_REPETIDO: _plan("MK933", ABAS, ["MK933", "MK933"]),
        ID_MK_DE_OUTRO: _plan("MK934", ABAS, ["MK934", "MK800"]),
        ID_DATA_RUIM: _plan("MK935", ABAS, ["MK935"],
                            [["1", "01/02/2026"], ["2", "02/02/2026"], ["3", "amanhã"], ["4", "04/02/2026"],
                             ["5", "05/02/2026"], ["6", "06/02/2026"]]),
        ID_JOAO: {"titulo": "Alocação João", "abas": ["BANCO_BI"], "valores": {"BANCO_BI": (["DATA"], [["01/01/2026"]])}},
    }

    def conta_servico(self):
        return "leitor@projeto-teste.iam.gserviceaccount.com"

    def meta(self, sid):
        if sid == ID_SEM_ACESSO:
            return {"acesso": "sem_acesso"}
        p = self.planilhas.get(sid)
        if not p:
            return {"acesso": "nao_existe"}
        return {"acesso": "ok", "titulo": p["titulo"], "abas": p["abas"]}

    def valores(self, sid, abas):
        return {a: self.planilhas[sid]["valores"][a] for a in abas}


class FakeBanco:
    def __init__(self):
        self.auditoria_gravada = []

    def tabelas_existentes(self):
        return {"raw_cronogramas.mk926_00___BANCO"}

    def mks_dos_cronogramas(self):
        return {"MK800": ["mk800_00___BANCO"], "MK926": ["mk926_00___BANCO"]}

    def auditar(self, por, acao, fonte, detalhe, resultado):
        self.auditoria_gravada.append({"por": por, "acao": acao, "fonte": fonte, "resultado": resultado})

    def auditoria(self, limite, fonte):
        return self.auditoria_gravada[-limite:]

    def execucoes(self, chaves, syncs=5):
        return [{"sync_id": 7, "tabela": "mk926_00___BANCO", "linhas": 12, "status": "ok", "erro": None, "fim": None}]

    def apagar_tabelas(self, tabelas):
        pass


class FakeExecutor:
    def __init__(self):
        self.rodadas = []

    def rodar(self, fonte, secao):
        self.rodadas.append(fonte["nome"])
        return {"fonte": fonte["nome"], "tabelas": {"mk930_00___BANCO": 2}, "avisos": []}

    def amostra(self, fonte):
        return [{"tabela": fonte["tabela"], "colunas": ["a", "b"], "linhas": 3}]


QUEM = {"X-Auth-Request-Email": "fulano@mekatronik.com.br"}


class TelaClaudebyte(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name) / "fontes.yaml"
        self.cfg.write_text(FONTES, encoding="utf-8")
        os.environ["CLAUDEBYTE_CONFIG"] = str(self.cfg)
        os.environ["CLAUDEBYTE_PRESETS"] = str(RAIZ / "presets.yaml")
        from claudebyte import servico
        from fastapi.testclient import TestClient
        from tela import app as tela_app

        self.servico = servico
        servico.google, servico.banco, servico.executor = FakeGoogle(), FakeBanco(), FakeExecutor()
        self.c = TestClient(tela_app.app)

    def tearDown(self):
        self.tmp.cleanup()

    def validar(self, preset, **campos):
        r = self.c.post("api/validar", json={"preset": preset, "campos": campos}, headers=QUEM)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def checagem(self, resp, cid):
        return next(c for c in resp["checagens"] if c["id"] == cid)

    # história: só entra quem passou pela borda
    def test_sem_email_da_borda_recusa(self):
        self.assertEqual(self.c.get("api/presets").status_code, 401)

    def test_pagina_abre(self):
        r = self.c.get("", headers=QUEM)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Claude-byte", r.text)

    # história: cronograma novo com tudo certo
    def test_cronograma_certo_deriva_prefixo_minusculo(self):
        r = self.validar("cronograma", codigo="MK 930", planilha=f"https://docs.google.com/spreadsheets/d/{ID_930}/edit#gid=0")
        self.assertTrue(r["ok"], r["checagens"])
        self.assertEqual(r["fonte"]["nome"], "mk930")
        self.assertEqual(r["fonte"]["prefixo"], "mk930_")
        self.assertEqual(r["fonte"]["schema"], "raw_cronogramas")
        self.assertEqual(r["fonte"]["abas"], ["00 - ATIVIDADES", "00 - BANCO", "00 - ENTREGAS"])
        self.assertEqual(r["tabelas"], ["raw_cronogramas.mk930_00___ATIVIDADES", "raw_cronogramas.mk930_00___BANCO",
                                        "raw_cronogramas.mk930_00___ENTREGAS"])

    def test_codigo_invalido_bloqueia(self):
        r = self.validar("cronograma", codigo="projeto novo", planilha=ID_930)
        self.assertFalse(r["ok"])
        self.assertEqual(self.checagem(r, "campo:codigo")["nivel"], "bloqueio")

    # história: planilha que a conta de serviço não lê
    def test_sem_acesso_mostra_conta_e_passos(self):
        r = self.validar("cronograma", codigo="940", planilha=ID_SEM_ACESSO)
        self.assertFalse(r["ok"])
        self.assertEqual(self.checagem(r, "acesso")["nivel"], "bloqueio")
        self.assertFalse(r["acesso"]["tem_acesso"])
        self.assertEqual(r["acesso"]["conta_servico"], "leitor@projeto-teste.iam.gserviceaccount.com")
        self.assertEqual(r["acesso"]["url_planilha"], f"https://docs.google.com/spreadsheets/d/{ID_SEM_ACESSO}/edit")
        self.assertEqual(len(r["acesso"]["passos"]), 5)

    def test_link_que_nao_existe(self):
        r = self.validar("cronograma", codigo="941", planilha="https://docs.google.com/spreadsheets/d/NAO_EXISTE_xxxxxxxxxxxxxxxxxxxxxx/edit")
        self.assertEqual(self.checagem(r, "acesso")["titulo"], "Planilha não encontrada")

    # história: aba com nome quase certo
    def test_aba_parecida_sugere_renomear(self):
        r = self.validar("cronograma", codigo="932", planilha=ID_ABA_TORTA)
        c = self.checagem(r, "aba:00 - BANCO")
        self.assertEqual(c["nivel"], "bloqueio")
        self.assertEqual(c["encontrada"], "00 - banco ")
        self.assertIn("para “00 - BANCO”", c["mensagem"])

    # história: MK duplicado
    def test_mk_repetido_na_propria_planilha(self):
        r = self.validar("cronograma", codigo="933", planilha=ID_MK_REPETIDO)
        c = self.checagem(r, "mk_duplicado")
        self.assertEqual(c["nivel"], "bloqueio")
        self.assertEqual(c["repetidos_na_planilha"], {"MK933": [2, 3]})

    def test_mk_que_ja_esta_em_outro_cronograma(self):
        r = self.validar("cronograma", codigo="934", planilha=ID_MK_DE_OUTRO)
        c = self.checagem(r, "mk_duplicado")
        self.assertEqual(c["nivel"], "bloqueio")
        self.assertEqual(c["em_outros_cronogramas"], {"MK800": ["mk800"]})

    # história: código e planilha já cadastrados
    def test_codigo_ja_cadastrado(self):
        r = self.validar("cronograma", codigo="mk926", planilha=ID_930)
        self.assertEqual(self.checagem(r, "nome_livre")["nivel"], "bloqueio")

    def test_planilha_ja_cadastrada_em_outra_fonte(self):
        r = self.validar("cronograma", codigo="950", planilha="PLANILHA_DO_MK926_xxxxxxxxxxxxxxxxxxxx")
        c = self.checagem(r, "planilha_livre")
        self.assertEqual(c["nivel"], "bloqueio")
        self.assertEqual(c["fonte_existente"], "mk926")

    # história: data fora do padrão aponta a célula
    def test_data_fora_do_padrao_aponta_celula(self):
        r = self.validar("cronograma", codigo="935", planilha=ID_DATA_RUIM)
        c = self.checagem(r, "datas")
        self.assertEqual(c["nivel"], "aviso")
        self.assertEqual(c["achados"][0]["celulas"], ["B4"])
        self.assertTrue(r["ok"])  # aviso não bloqueia

    # história: cadastrar grava, preserva o arquivo e traz na hora
    def test_cadastrar_grava_preserva_e_extrai(self):
        r = self.c.post("api/cadastrar", json={"preset": "cronograma", "campos": {"codigo": "930", "planilha": ID_930}},
                        headers=QUEM)
        self.assertEqual(r.status_code, 200, r.text)
        corpo = r.json()
        self.assertEqual(corpo["extracao"]["tabelas"], {"mk930_00___BANCO": 2})
        novo = self.cfg.read_text(encoding="utf-8")
        # o que já existia continua igual, letra por letra; a entrada nova entra no fim da seção sheets
        self.assertTrue(novo.startswith(FONTES.split("flowup:")[0]))
        self.assertTrue(novo.endswith("flowup:" + FONTES.split("flowup:")[1]))
        self.assertIn("- nome: mk930\n  preset: cronograma\n", novo)
        self.assertIn("  cadastrado_por: fulano@mekatronik.com.br\n", novo)
        self.assertEqual(self.servico.executor.rodadas, ["mk930"])
        self.assertEqual(self.servico.banco.auditoria_gravada[-1]["acao"], "cadastrar")
        lista = self.c.get("api/fontes", params={"texto": "mk930"}, headers=QUEM).json()
        self.assertEqual([f["nome"] for f in lista["fontes"]], ["mk930"])

    def test_cadastrar_bloqueado_nao_mexe_no_arquivo(self):
        r = self.c.post("api/cadastrar", json={"preset": "cronograma", "campos": {"codigo": "926", "planilha": ID_930}},
                        headers=QUEM)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), FONTES)

    # história: desativar e reativar
    def test_desativar_e_reativar_so_mexe_no_ativo(self):
        r = self.c.post("api/fontes/maria_lima/desativar", json={"motivo": "saiu da empresa"}, headers=QUEM)
        self.assertEqual(r.status_code, 200, r.text)
        txt = self.cfg.read_text(encoding="utf-8")
        # maria_lima não tinha a linha ativo: ela entra logo depois do nome, e o resto não muda
        self.assertEqual(txt, FONTES.replace("- nome: maria_lima\n", "- nome: maria_lima\n  ativo: false\n"))
        self.c.post("api/fontes/maria_lima/reativar", headers=QUEM)
        self.assertIn("- nome: maria_lima\n  ativo: true\n", self.cfg.read_text(encoding="utf-8"))
        self.c.post("api/fontes/mk926/desativar", headers=QUEM)
        # mk926 já tinha ativo: true, que vira false no lugar; maria_lima ficou com a linha que ganhou
        self.assertEqual(self.cfg.read_text(encoding="utf-8"),
                         FONTES.replace("  - 00 - BANCO\n  ativo: true\n", "  - 00 - BANCO\n  ativo: false\n")
                         .replace("- nome: maria_lima\n", "- nome: maria_lima\n  ativo: true\n"))

    def test_fonte_fixa_nao_se_desativa_pela_tela(self):
        self.assertEqual(self.c.post("api/fontes/flowup/desativar", headers=QUEM).status_code, 400)

    # história: alocação individual
    def test_alocacao_deriva_nome_da_pessoa(self):
        r = self.validar("alocacao_individual", pessoa="João  Araújo", planilha=ID_JOAO)
        self.assertEqual(r["fonte"]["nome"], "joao_araujo")
        self.assertEqual(r["fonte"]["prefixo"], "joao_araujo_")
        self.assertEqual(r["tabelas"], ["public.joao_araujo_BANCO_BI"])

    # história: fonte avulsa com governança
    def test_schema_de_camada_do_dbt_bloqueia(self):
        r = self.validar("planilha_avulsa", nome="metas", planilha=ID_JOAO, schema="mart_metas", abas=["BANCO_BI"])
        self.assertEqual(self.checagem(r, "campo:schema")["nivel"], "bloqueio")

    def test_segredo_so_por_variavel_claudebyte(self):
        r = self.validar("mysql_tabelas", nome="erp", url_env="SENHA_DO_ERP", tabelas=["pedidos"], schema="raw_erp")
        self.assertEqual(self.checagem(r, "campo:url_env")["nivel"], "bloqueio")

    def test_url_interna_bloqueia(self):
        r = self.validar("csv_url", nome="interno", url="https://127.0.0.1/x.csv", schema="raw_x", tabela="t")
        self.assertEqual(self.checagem(r, "campo:url")["nivel"], "bloqueio")

    # história: rodar agora e ver o resultado
    def test_rodar_e_ver_resultado(self):
        r = self.c.post("api/fontes/mk926/rodar", headers=QUEM)
        self.assertEqual(r.status_code, 200)
        v = self.c.get("api/fontes/mk926/resultado", headers=QUEM).json()
        self.assertEqual(v["status"], "ok")
        self.assertEqual(v["ultimo"][0]["linhas"], 12)


if __name__ == "__main__":
    unittest.main()
