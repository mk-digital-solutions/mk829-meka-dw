"""Power BI no Claude-Metadata: o scanner vira tabelas, medidas com DAX e origem no Power Query, ligadas à linhagem.

    python3 -m unittest discover -s nuvem/catalogo/testes -v

Ponto de teste: powerbi.normalizar(scanResult) e linhagem.montar(..., powerbi_modelo=...); a pergunta é a do Hugo,
"como é calculada a medida X", respondida por linhagem.consultar(nó, medida, "tras"). Dados fictícios.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import linhagem  # noqa: E402
import powerbi  # noqa: E402

PG = 'let Fonte = PostgreSQL.Database("dw.exemplo:47832", "postgres"), t = Fonte{[Schema="mart_x",Item="fct_entregas"]}[Data] in t'
GS = ('let Fonte = Csv.Document(Web.Contents("https://docs.google.com/spreadsheets/d/PLANILHAGESTAO000000000/'
      'export?format=csv&gid=111")), P = Table.PromoteHeaders(Fonte) in P')
SCAN = {"workspaces": [{"id": "w1", "name": "MEKATRONIK", "reports": [{"id": "r1", "name": "Painel", "datasetId": "d1"}],
    "datasets": [{"id": "d1", "name": "[APP] Gestão", "tables": [
        {"name": "Entregas DW", "source": [{"expression": PG}],
         "columns": [{"name": "VALOR", "dataType": "Double"}, {"name": "ENTREGA", "dataType": "String"},
                     {"name": "Valor x2", "dataType": "Double", "expression": "'Entregas DW'[VALOR] * 2"}],
         "measures": [{"name": "Valor Total", "expression": "SUM('Entregas DW'[VALOR])"}]},
        {"name": "Banco - Entregas", "source": [{"expression": GS}],
         "columns": [{"name": "FAT. SERVIÇO", "dataType": "Double"}],
         "measures": [{"name": "Capacidade de Entrega", "expression": "SUM('Banco - Entregas'[FAT. SERVIÇO]) + [Valor Total]"}]},
    ]}, {"id": "d2", "name": "Usage Metrics", "tables": []}]}]}
INV = {"mart_x.fct_entregas": ["VALOR", "ENTREGA"], "mart_x.fct_gestao": ["FAT_SERVICO"]}
CONS = {"planilha_gestao": {"spreadsheet_id": "OUTRA", "abas": {"BANCO_ENTREGAS_BI": ["mart_x", "fct_gestao"]},
                            "cabecalhos": {"BANCO_ENTREGAS_BI": ["FAT. SERVIÇO"]}},
        "powerbi_planilhas_gestao": ["PLANILHAGESTAO000000000"],
        "powerbi": [{"dataset": "[APP] Gestão", "tabela": "Velha", "le": "mart_x.fct_entregas", "colunas": ["VALOR"]}],
        "powerbi_direto": {"schemas": ["mart_x"]}}


def modelo(scan=SCAN):
    m = powerbi.normalizar(copy.deepcopy(scan), gerado_em="25/12/2026 00:00")
    for d in m["datasets"]:   # o que claudemetadata.powerbi_modelo faz com a API do Sheets
        for t in d["tabelas"]:
            for o in t["origens"]:
                if o.get("gid") == "111":
                    o["aba"] = "BANCO_ENTREGAS_BI"
    return m


class TestNormalizar(unittest.TestCase):
    def test_tabelas_medidas_origem(self):
        m = modelo()
        self.assertEqual([d["nome"] for d in m["datasets"]], ["[APP] Gestão"])   # sem esquema fica de fora
        t = m["datasets"][0]["tabelas"][0]
        self.assertEqual(t["medidas"], {"Valor Total": "SUM('Entregas DW'[VALOR])"})
        self.assertIn("Valor x2", t["calculadas"])
        self.assertEqual(t["origens"][0]["tabela"], "mart_x.fct_entregas")
        self.assertEqual(m["datasets"][0]["relatorios"][0]["nome"], "Painel")

    def test_hash_ignora_ordem_e_muda_com_o_dax(self):
        h = modelo()["hash"]
        inv = copy.deepcopy(SCAN)
        inv["workspaces"][0]["datasets"][0]["tables"].reverse()
        self.assertEqual(modelo(inv)["hash"], h)
        mud = copy.deepcopy(SCAN)
        mud["workspaces"][0]["datasets"][0]["tables"][0]["measures"][0]["expression"] = "AVERAGE('Entregas DW'[VALOR])"
        self.assertNotEqual(modelo(mud)["hash"], h)


class TestLinhagem(unittest.TestCase):
    def setUp(self):
        self.g = linhagem.montar(INV, [], {}, [], CONS, powerbi_modelo=modelo())

    def test_medida_volta_ate_o_dw_e_a_planilha(self):
        nid = "consumidor:powerbi/[APP] Gestão/Banco - Entregas"
        q = linhagem.consultar(self.g, nid, "Capacidade de Entrega", "tras")
        alcance = {(c["no"], c["coluna"]) for c in q["colunas"]}
        self.assertIn(("consumidor:powerbi/[APP] Gestão/Entregas DW", "Valor Total"), alcance)
        self.assertIn(("mart_x.fct_entregas", "VALOR"), alcance)
        self.assertIn(("consumidor:planilha_gestao/BANCO_ENTREGAS_BI", "FAT. SERVIÇO"), alcance)
        self.assertIn(("mart_x.fct_gestao", "FAT_SERVICO"), alcance)

    def test_scanner_substitui_o_retrato_e_a_inferencia(self):
        self.assertNotIn("consumidor:powerbi/[APP] Gestão/Velha", self.g["nos"])
        self.assertNotIn("consumidor:powerbi_direto", self.g["nos"])
        n = self.g["nos"]["consumidor:powerbi/[APP] Gestão/Entregas DW"]
        self.assertEqual(n["medidas"]["Valor Total"], "SUM('Entregas DW'[VALOR])")
        self.assertEqual(n["relatorios"], ["Painel"])

    def test_sem_scanner_vale_o_yml(self):
        g = linhagem.montar(INV, [], {}, [], CONS)
        self.assertIn("consumidor:powerbi/[APP] Gestão/Velha", g["nos"])
        self.assertIn("consumidor:powerbi_direto", g["nos"])


if __name__ == "__main__":
    unittest.main()
