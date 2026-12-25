"""Catálogo e execução das ferramentas MCP do Meka DW (sistema `dw` no Meka Gateway).

Nomes no padrão aprovado pelo Hugo em 24/12/2026: `<area>_<verbo>[_objeto]`, snake_case, português; o cliente vê
`meka-gateway__dw__<ferramenta>`. Leitura e escrita vêm declaradas em annotations.readOnlyHint (o gateway usa essa
marca antes de qualquer heurística de nome, KbUpstream.isWrite). Destrutivas levam destructiveHint, o texto
"Destructive / Confirm must be true" e o parâmetro `confirm` obrigatório (procedimento app-google-login-mcp-gateway).

Toda ferramenta confere o papel da pessoa em governanca.papeis (PERMISSAO) antes de rodar, mesmo que o gateway já
tenha filtrado pelos grupos.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import airflow_api
import auditoria
import banco
import config
import contrib
import guarda
import nao_confiavel as nc
import papeis
from airflow_api import api, q

TODOS = {"leitor", "gestao", "elevado", "admin"}
CONTRIB = {"gestao", "elevado", "admin"}
EQUIPE = {"elevado", "admin"}
ADMIN = {"admin"}

AVISO_ESCRITA = " Grava no Meka DW: confirme com a pessoa antes de chamar."
DESTRUTIVA = " Destrutiva (Destructive): exige confirm = true (Confirm must be true); confirme com a pessoa antes."

S = lambda d="": {"type": "string", "description": d}  # noqa: E731
I = lambda d="": {"type": "integer", "description": d}  # noqa: E731
B = lambda d="": {"type": "boolean", "description": d}  # noqa: E731
CONFIRM = {"type": "boolean", "description": "Precisa ser true: a pessoa confirmou esta ação."}
AGILIZA = {"type": "string", "description": "Opcional: número da solicitação do Agiliza que pediu esta mudança (aberta pelo "
           "cliente no Gateway, em nome da pessoa). Fica registrado e aparece nas listagens."}
AGILIZA_RE = re.compile(r"[A-Za-z0-9#./-]{1,40}")


def _agiliza(a):
    v = a.get("agiliza_numero")
    if v in (None, ""):
        return None
    v = str(v).strip()
    if not AGILIZA_RE.fullmatch(v):
        raise Recusa("agiliza_numero inválido (ex.: 1234 ou SOL-1234).")
    return v

TOOLS: list[dict] = []
PERMISSAO: dict[str, set] = {}
_H: dict = {}


def ferramenta(nome, descricao, props=None, obrig=None, leitura=True, quem=TODOS, destrutiva=False):
    def reg(fn):
        d = descricao + (" Só lê." if leitura else (DESTRUTIVA if destrutiva else AVISO_ESCRITA))
        p = dict(props or {})
        req = list(obrig or [])
        if destrutiva or (not leitura and "confirm" in p):
            p["confirm"] = CONFIRM
            if "confirm" not in req:
                req.append("confirm")
        TOOLS.append({"name": nome, "description": d,
                      "inputSchema": {"type": "object", "properties": p, "required": req, "additionalProperties": False},
                      "annotations": {"readOnlyHint": leitura, "destructiveHint": destrutiva,
                                      "idempotentHint": leitura, "openWorldHint": False}})
        PERMISSAO[nome] = set(quem)
        _H[nome] = fn
        return fn
    return reg


class Recusa(papeis.Recusa):
    pass


def _confirmado(a):
    if a.get("confirm") is not True:
        raise Recusa("Ação não executada: confirm precisa ser true, depois de a pessoa confirmar.")


def _str(a, k, obrig=True, maximo=500):
    v = a.get(k)
    if v is None or v == "":
        if obrig:
            raise Recusa(f"Argumento obrigatório ausente: {k}.")
        return None
    if not isinstance(v, str):
        raise Recusa(f"Argumento '{k}' deve ser texto.")
    return v.strip()[:maximo]


def _int(a, k, padrao, minimo=1, maximo=500):
    v = a.get(k, padrao)
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v)
    if not isinstance(v, int) or isinstance(v, bool):
        raise Recusa(f"Argumento '{k}' deve ser número inteiro.")
    return max(minimo, min(v, maximo))


DAG_RE = re.compile(r"[A-Za-z0-9_.-]{1,250}")


def _dag(a):
    d = _str(a, "dag_id", maximo=250)
    if not DAG_RE.fullmatch(d):
        raise Recusa("dag_id inválido.")
    return d


# ======================================================================== painel
@ferramenta("painel_ver_saude",
            "Saúde do Meka DW (o mesmo do /painel/, atualizado a cada 5 minutos): tamanho do banco, tabelas por camada, "
            "últimas extrações do Claude-byte, última execução de cada DAG, falhas em 24 h, memória, disco e certificado.")
def painel_ver_saude(email, papel, a):
    p = Path(config.PAINEL_JSON)
    if not p.exists():
        raise Recusa("O painel ainda não gerou o status.json.")
    return nc.envelope(email, papel, "painel", json.loads(p.read_text(encoding="utf-8")))


# ======================================================================== airflow
def _ultima_execucao(dag_id):
    r = api("GET", f"/dags/{q(dag_id)}/dagRuns", params={"limit": 1, "order_by": "-run_after"})
    runs = r.get("dag_runs") or []
    if not runs:
        return None
    x = runs[0]
    return {"run_id": x.get("dag_run_id"), "estado": x.get("state"), "inicio": x.get("start_date"), "fim": x.get("end_date")}


@ferramenta("airflow_listar_dags",
            "Lista as DAGs do Airflow do Meka DW (extração Claude-byte, dbt, catálogo, orquestração): pausada ou não, "
            "agendamento, tags, próxima execução e a última execução com estado. Filtros: texto no dag_id e tag.",
            {"texto": S("Parte do dag_id (ex.: cronogramas)."), "tag": S("Tag (ex.: dbt, claudebyte, ingestao).")})
def airflow_listar_dags(email, papel, a):
    params = {"limit": 200}
    if a.get("texto"):
        params["dag_id_pattern"] = _str(a, "texto", maximo=100)
    if a.get("tag"):
        params["tags"] = _str(a, "tag", maximo=100)
    r = api("GET", "/dags", params=params)
    out = []
    for d in r.get("dags", []):
        out.append({"dag_id": d["dag_id"], "pausada": d.get("is_paused"), "agendamento": d.get("timetable_summary"),
                    "tags": [t.get("name") for t in d.get("tags") or []], "proxima": d.get("next_dagrun_run_after"),
                    "erro_de_import": d.get("has_import_errors"), "ultima_execucao": _ultima_execucao(d["dag_id"])})
    return nc.envelope(email, papel, "airflow_dags", out, {"total": len(out)})


@ferramenta("airflow_ver_dag",
            "Detalhes de uma DAG (descrição, agendamento, dono, tarefas, parâmetros) e as últimas 10 execuções.",
            {"dag_id": S("Id da DAG (de airflow_listar_dags).")}, ["dag_id"])
def airflow_ver_dag(email, papel, a):
    d = _dag(a)
    det = api("GET", f"/dags/{q(d)}/details")
    tarefas = api("GET", f"/dags/{q(d)}/tasks")
    runs = api("GET", f"/dags/{q(d)}/dagRuns", params={"limit": 10, "order_by": "-run_after"})
    dados = {"dag_id": d, "descricao": det.get("description"), "pausada": det.get("is_paused"),
             "agendamento": det.get("timetable_summary"), "donos": det.get("owners"), "tags": [t.get("name") for t in det.get("tags") or []],
             "parametros": det.get("params"), "tarefas": [t.get("task_id") for t in tarefas.get("tasks", [])][:200],
             "execucoes": [{"run_id": x.get("dag_run_id"), "estado": x.get("state"), "tipo": x.get("run_type"),
                            "inicio": x.get("start_date"), "fim": x.get("end_date"), "nota": x.get("note")}
                           for x in runs.get("dag_runs", [])]}
    return nc.envelope(email, papel, "airflow_dag", dados)


@ferramenta("airflow_listar_execucoes",
            "Execuções de uma DAG, da mais recente para a mais antiga, com estado (success, failed, running, queued).",
            {"dag_id": S("Id da DAG."), "estado": {"type": "string", "enum": ["success", "failed", "running", "queued"]},
             "limite": I("Quantas (padrão 20, máximo 100).")}, ["dag_id"])
def airflow_listar_execucoes(email, papel, a):
    d = _dag(a)
    params = {"limit": _int(a, "limite", 20, maximo=100), "order_by": "-run_after"}
    if a.get("estado"):
        params["state"] = a["estado"]
    r = api("GET", f"/dags/{q(d)}/dagRuns", params=params)
    out = [{"run_id": x.get("dag_run_id"), "estado": x.get("state"), "tipo": x.get("run_type"), "inicio": x.get("start_date"),
            "fim": x.get("end_date"), "nota": x.get("note")} for x in r.get("dag_runs", [])]
    return nc.envelope(email, papel, "airflow_execucoes", out, {"dag_id": d, "total": r.get("total_entries")})


@ferramenta("airflow_ver_execucao",
            "Uma execução de DAG com o estado de cada tarefa (inclusive as mapeadas, com map_index), início, fim e tentativa.",
            {"dag_id": S("Id da DAG."), "run_id": S("Id da execução (de airflow_listar_execucoes).")}, ["dag_id", "run_id"])
def airflow_ver_execucao(email, papel, a):
    d, rid = _dag(a), _str(a, "run_id", maximo=250)
    run = api("GET", f"/dags/{q(d)}/dagRuns/{q(rid)}")
    tis = api("GET", f"/dags/{q(d)}/dagRuns/{q(rid)}/taskInstances", params={"limit": 500})
    tarefas = [{"task_id": t.get("task_id"), "map_index": t.get("map_index"), "estado": t.get("state"),
                "tentativa": t.get("try_number"), "inicio": t.get("start_date"), "fim": t.get("end_date"),
                "duracao_s": t.get("duration")} for t in tis.get("task_instances", [])]
    contagem = {}
    for t in tarefas:
        contagem[t["estado"] or "sem estado"] = contagem.get(t["estado"] or "sem estado", 0) + 1
    return nc.envelope(email, papel, "airflow_execucao", {"execucao": {"estado": run.get("state"), "inicio": run.get("start_date"),
                       "fim": run.get("end_date"), "nota": run.get("note"), "conf": run.get("conf")}, "tarefas": tarefas[:300]},
                       {"dag_id": d, "run_id": rid, "por_estado": contagem})


@ferramenta("airflow_ver_log",
            "Log de uma tarefa de uma execução (as últimas linhas). Para tarefa mapeada, informe map_index.",
            {"dag_id": S("Id da DAG."), "run_id": S("Id da execução."), "task_id": S("Id da tarefa."),
             "tentativa": I("Tentativa (padrão: a última)."), "map_index": I("Índice da tarefa mapeada (padrão -1)."),
             "linhas": I("Quantas linhas do fim (padrão 150, máximo 600).")}, ["dag_id", "run_id", "task_id"])
def airflow_ver_log(email, papel, a):
    d, rid, tid = _dag(a), _str(a, "run_id", maximo=250), _str(a, "task_id", maximo=250)
    mi = a.get("map_index", -1)
    mi = mi if isinstance(mi, int) and not isinstance(mi, bool) else -1
    tent = a.get("tentativa")
    if not isinstance(tent, int) or isinstance(tent, bool):
        ti = api("GET", f"/dags/{q(d)}/dagRuns/{q(rid)}/taskInstances/{q(tid)}" + (f"/{mi}" if mi >= 0 else ""))
        tent = max(1, int(ti.get("try_number") or 1))
    r = api("GET", f"/dags/{q(d)}/dagRuns/{q(rid)}/taskInstances/{q(tid)}/logs/{tent}",
            params={"map_index": mi, "full_content": "true"})
    conteudo = r.get("content")
    linhas = []
    if isinstance(conteudo, list):
        for e in conteudo:
            if isinstance(e, dict):
                ts = e.get("timestamp") or ""
                linhas.append(f"{ts} {e.get('level', '')} {e.get('event', '')}".strip())
            else:
                linhas.append(str(e))
    else:
        linhas = str(conteudo or "").splitlines()
    n = _int(a, "linhas", 150, maximo=600)
    texto = "\n".join(l[:1000] for l in linhas[-n:])
    return nc.envelope(email, papel, "airflow_log", texto, {"dag_id": d, "run_id": rid, "task_id": tid, "tentativa": tent,
                       "linhas_no_log": len(linhas)})


@ferramenta("airflow_disparar_dag",
            "Dispara uma execução manual de uma DAG agora (fora do agendamento). A nota da execução registra quem pediu. "
            "Cuidado com DAGs de transformação: o pipeline_transformacao já roda de hora em hora no :30.",
            {"dag_id": S("Id da DAG."), "motivo": S("Por que disparar (vai na nota da execução)."),
             "conf": {"type": "object", "description": "Parâmetros da execução (opcional)."}},
            ["dag_id", "motivo"], leitura=False, quem=EQUIPE)
def airflow_disparar_dag(email, papel, a):
    d, motivo = _dag(a), _str(a, "motivo")
    conf = a.get("conf") if isinstance(a.get("conf"), dict) else {}
    r = api("POST", f"/dags/{q(d)}/dagRuns", {"logical_date": None, "conf": conf,
                                              "note": f"Disparado por {email} pelo Meka Gateway: {motivo}"[:1000]})
    return nc.resposta({"dag_id": d, "run_id": r.get("dag_run_id"), "estado": r.get("state"),
                        "proximo_passo": "acompanhe com airflow_ver_execucao"})


def _pausar(email, a, pausar: bool):
    d, motivo = _dag(a), _str(a, "motivo")
    r = api("PATCH", f"/dags/{q(d)}", {"is_paused": pausar}, params={"update_mask": "is_paused"})
    return nc.resposta({"dag_id": d, "pausada": r.get("is_paused"), "motivo": motivo})


@ferramenta("airflow_pausar_dag",
            "Pausa uma DAG: ela para de ser agendada (as execuções em curso terminam). Para retomar, airflow_retomar_dag.",
            {"dag_id": S("Id da DAG."), "motivo": S("Por que pausar (fica na auditoria).")}, ["dag_id", "motivo"],
            leitura=False, quem=EQUIPE)
def airflow_pausar_dag(email, papel, a):
    return _pausar(email, a, True)


@ferramenta("airflow_retomar_dag", "Tira a pausa de uma DAG: ela volta a ser agendada.",
            {"dag_id": S("Id da DAG."), "motivo": S("Por que retomar (fica na auditoria).")}, ["dag_id", "motivo"],
            leitura=False, quem=EQUIPE)
def airflow_retomar_dag(email, papel, a):
    return _pausar(email, a, False)


@ferramenta("airflow_reexecutar_falhas",
            "Limpa as tarefas que falharam (failed e upstream_failed) de uma execução, para o Airflow rodá-las de novo. "
            "As tarefas bem-sucedidas ficam como estão.",
            {"dag_id": S("Id da DAG."), "run_id": S("Id da execução."), "motivo": S("Por que reexecutar.")},
            ["dag_id", "run_id", "motivo"], leitura=False, quem=EQUIPE)
def airflow_reexecutar_falhas(email, papel, a):
    d, rid, _ = _dag(a), _str(a, "run_id", maximo=250), _str(a, "motivo")
    r = api("POST", f"/dags/{q(d)}/clearTaskInstances",
            {"dry_run": False, "only_failed": True, "dag_run_id": rid, "reset_dag_runs": True})
    tis = r.get("task_instances", [])
    return nc.resposta({"dag_id": d, "run_id": rid, "tarefas_limpas": [f"{t.get('task_id')}[{t.get('map_index')}]" for t in tis][:100],
                        "total": len(tis)})


# ======================================================================== catálogo
def _catalogo():
    p = Path(config.CATALOGO_JSON)
    if not p.exists():
        raise Recusa("O catálogo ainda não foi gerado (DAG claudemetadata_catalogo).")
    return json.loads(p.read_text(encoding="utf-8"))


@ferramenta("catalogo_buscar_tabela",
            "Busca tabelas no catálogo do Meka DW (Claude-Metadata) por texto no nome, na descrição ou nos nomes de coluna. "
            "Devolve schema, tabela, descrição, linhas estimadas e quantas colunas.",
            {"texto": S("O que procurar (ex.: entregas, colaborador, faturamento)."), "schema": S("Filtrar um schema (ex.: mart_cronogramas)."),
             "limite": I("Quantas (padrão 30, máximo 100).")}, ["texto"])
def catalogo_buscar_tabela(email, papel, a):
    t = _str(a, "texto", maximo=100).lower()
    sch = (_str(a, "schema", False, 100) or "").lower()
    achados = []
    for tb in _catalogo().get("tabelas", []):
        if sch and tb["schema"].lower() != sch:
            continue
        alvo = " ".join([tb["schema"], tb["tabela"], tb.get("descricao") or ""] + [c.get("nome", "") for c in tb.get("colunas", [])]).lower()
        if t in alvo:
            achados.append({"schema": tb["schema"], "tabela": tb["tabela"], "descricao": tb.get("descricao"),
                            "linhas_estimadas": tb.get("linhas_estimadas"), "colunas": len(tb.get("colunas", [])),
                            "ausente_no_banco": tb.get("ausente_no_banco", False)})
    lim = _int(a, "limite", 30, maximo=100)
    return nc.envelope(email, papel, "catalogo", achados[:lim], {"total": len(achados)})


@ferramenta("catalogo_ver_tabela",
            "Uma tabela do catálogo: descrição, fonte, dono, linhas estimadas, tamanho e as colunas com tipo e descrição.",
            {"schema": S("Schema (ex.: mart_flowup)."), "tabela": S("Tabela (ex.: fct_tasks).")}, ["schema", "tabela"])
def catalogo_ver_tabela(email, papel, a):
    s, t = _str(a, "schema", maximo=100), _str(a, "tabela", maximo=200)
    for tb in _catalogo().get("tabelas", []):
        if tb["schema"] == s and tb["tabela"] == t:
            return nc.envelope(email, papel, "catalogo_tabela", tb)
    raise Recusa(f"{s}.{t} não está no catálogo (busque com catalogo_buscar_tabela).")


_LIN: dict = {}


def _linhagem():
    """O grafo de linhagem (linhagem.json, gerado pela DAG claudemetadata_catalogo), relido quando muda."""
    p = Path(config.LINHAGEM_JSON)
    if not p.exists():
        raise Recusa("A linhagem ainda não foi gerada (DAG claudemetadata_catalogo).")
    m = p.stat().st_mtime
    if _LIN.get("mtime") != m:
        if config.CATALOGO_CODIGO not in sys.path:
            sys.path.append(config.CATALOGO_CODIGO)
        import linhagem
        _LIN.update(mtime=m, grafo=json.loads(p.read_text(encoding="utf-8")), mod=linhagem)
    return _LIN["mod"], _LIN["grafo"]


@ferramenta("catalogo_ver_linhagem",
            "Linhagem do Meka DW, de tabela e de coluna, da fonte do Claude-byte (planilha e aba do Google, Flowup, "
            "OData, API, CSV) pelas camadas raw, stg, int e mart até a Planilha de Gestão e o Power BI. Sem tabela: as "
            "regras declaradas por camada. Com tabela (schema.tabela ou só o nome): todas as tabelas de onde ela vem e "
            "para onde vai. Com coluna: o caminho daquela coluna, coluna a coluna. Cada passo diz se é exato (lido do "
            "SQL compilado do dbt, da regra do extrator ou da DAG) ou inferido (pelo nome), e se a coluna só passa "
            "(direta) ou é calculada (transformada). Tabelas irmãs (os cronogramas mkXXX, as planilhas de cada pessoa) "
            "vêm agrupadas com a contagem.",
            {"tabela": S("schema.tabela ou parte do nome (ex.: mart_planilhas.fct_banco_bi, fct_entregas)."),
             "coluna": S("Opcional: a coluna da tabela (ex.: E_A_P__ENTREGA). Sem ela, a linhagem da tabela."),
             "direcao": {"type": "string", "enum": ["tras", "frente", "ambas"],
                         "description": "tras = de onde vem; frente = para onde vai; ambas (padrão)."}})
def catalogo_ver_linhagem(email, papel, a):
    t = _str(a, "tabela", False, 200)
    if not t:
        if a.get("coluna"):
            raise Recusa("Para ver a linhagem de uma coluna, diga a tabela também.")
        arestas = _catalogo().get("linhagem", [])
        return nc.envelope(email, papel, "linhagem", arestas,
                           {"total": len(arestas), "dica": "passe tabela (e coluna) para a linhagem de tabela e de coluna"})
    col = _str(a, "coluna", False, 200)
    direcao = a.get("direcao") or "ambas"
    lin, g = _linhagem()
    try:
        q = lin.consultar(g, t, col, direcao)
    except lin.ErroLinhagem as e:
        raise Recusa(str(e)) from None
    if not q.get("tabela"):
        return nc.envelope(email, papel, "linhagem", {"candidatas": q["candidatas"]},
                           {"nivel": q["nivel"], "aviso": f"'{t}' não identifica uma tabela só; escolha uma das candidatas"})
    r = lin.resumir(q)
    cab = {"nivel": r["nivel"], "tabela": r["tabela"], "coluna": r.get("coluna"), "direcao": direcao,
           "gerada_em": g.get("gerado_em"), "nos": len(q["nos"]), "avisos": g.get("avisos", [])}
    return nc.envelope(email, papel, "linhagem", r, cab)


@ferramenta("catalogo_ver_medida",
            "Como é calculada uma medida (ou coluna calculada) do Power BI da Mekatronik: o DAX, a tabela e o conjunto de "
            "dados onde ela mora, os relatórios que usam esse conjunto e o caminho do dado de trás para a frente, coluna "
            "a coluna, até as tabelas do Meka DW e as planilhas de origem. Lido pelo scanner do Power BI (modelo, não "
            "valores; sem páginas nem visuais). Ex.: 'como é calculada a capacidade de entrega?'.",
            {"medida": S("Nome ou parte do nome da medida (ex.: Capacidade de Entrega, Fat. Total)."),
             "dataset": S("Opcional: o conjunto de dados (ex.: [APP] Gestão Mekatronik).")}, ["medida"])
def catalogo_ver_medida(email, papel, a):
    m = _str(a, "medida", maximo=200).lower()
    ds = (_str(a, "dataset", False, 200) or "").lower()
    lin, g = _linhagem()
    if not g.get("powerbi"):
        raise Recusa("O modelo do Power BI ainda não foi lido pelo scanner (meka-dw-powerbi.timer na tauren).")
    achadas = []
    for nid, n in g["nos"].items():
        if n.get("sistema") != "Power BI" or not n.get("dataset") or (ds and ds not in n["dataset"].lower()):
            continue
        for tipo, dic in (("medida", n.get("medidas") or {}), ("coluna calculada", n.get("calculadas") or {})):
            for nome, dax in dic.items():
                if m == nome.lower() or m in nome.lower():
                    achadas.append((m == nome.lower(), nid, n, tipo, nome, dax))
    if not achadas:
        raise Recusa(f"Nenhuma medida do Power BI tem '{a['medida']}' no nome.")
    exatas = [x for x in achadas if x[0]]
    if len(exatas) != 1 and len(achadas) > 1:
        return nc.envelope(email, papel, "powerbi_medida",
                           {"candidatas": [{"medida": x[4], "tipo": x[3], "tabela": x[2]["rotulo"], "dataset": x[2]["dataset"]}
                                           for x in achadas[:40]]},
                           {"aviso": "mais de uma medida casa; repita com o nome exato (e o dataset, se precisar)", "total": len(achadas)})
    _, nid, n, tipo, nome, dax = exatas[0] if exatas else achadas[0]
    q = lin.consultar(g, nid, nome, "tras")
    r = lin.resumir(q)
    out = {"medida": nome, "tipo": tipo, "dax": dax, "tabela_powerbi": n["rotulo"].split(" · ")[-1], "dataset": n["dataset"],
           "relatorios_do_dataset": n.get("relatorios", []), "de_onde_vem": r}
    cab = {"modelo_lido_em": g["powerbi"].get("gerado_em"), "dataset_hash": n.get("dataset_hash"),
           "linhagem_gerada_em": g.get("gerado_em")}
    return nc.envelope(email, papel, "powerbi_medida", out, cab)


# ======================================================================== banco
# Defesa em profundidade: quem garante a leitura é o dw_leitura e a transação read only; isto só recusa cedo.
SQL_PROIBIDO = re.compile(r"(?is)\b(insert|update|delete|merge|truncate|drop|alter|create|grant|revoke|copy|call|"
                          r"vacuum|lock|refresh|pg_sleep|lo_import|lo_export|dblink|pg_read_file|pg_read_binary_file|"
                          r"pg_ls_dir|pg_terminate_backend|pg_cancel_backend|set_config)\b")


@ferramenta("banco_consultar_sql",
            "Roda um SELECT (ou WITH … SELECT) no DW com o papel dw_leitura (o mesmo do Power BI: só leitura, sem a "
            "governança nem o controle do Claude-byte), em transação só leitura, com tempo máximo de 30 s e até 500 "
            "linhas. Um comando por chamada.",
            {"sql": S("A consulta. Ex.: select * from mart_flowup.fct_tasks limit 10"),
             "limite": I("Máximo de linhas (padrão 100, máximo 500).")}, ["sql"])
def banco_consultar_sql(email, papel, a):
    sql = _str(a, "sql", maximo=20000)
    while sql.endswith(";"):
        sql = sql[:-1].rstrip()
    sem_coment = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    if ";" in sem_coment:
        raise Recusa("Um comando por chamada (sem ';' no meio).")
    if not re.match(r"(?is)\s*(select|with|table|values)\b", sem_coment) or SQL_PROIBIDO.search(re.sub(r'"(?:[^"]|"")*"', "x", re.sub(r"'(?:[^']|'')*'", "''", sem_coment))):
        raise Recusa("Só consultas de leitura (SELECT ou WITH … SELECT).")
    if not guarda.SQL.bater(email):
        raise Recusa("Consultas demais em pouco tempo (limite de 20 por minuto). Espere um pouco.")
    lim = _int(a, "limite", 100, maximo=500)
    with banco.leitura() as c:
        c.execute("set transaction read only")
        c.execute("set local statement_timeout = '30s'")
        cur = c.execute(f"select * from ({sql}) as consulta_mcp limit {lim + 1}")
        cols = [d.name for d in cur.description]
        linhas = cur.fetchall()
        c.rollback()
    mais = len(linhas) > lim
    linhas = [[r[k] for k in cols] for r in linhas[:lim]]
    texto = nc.envelope(email, papel, "sql", {"colunas": cols, "linhas": linhas},
                        {"linhas": len(linhas), "cortado_no_limite": mais})
    while len(texto.encode()) > 90_000 and len(linhas) > 1:
        linhas = linhas[: len(linhas) // 2]
        texto = nc.envelope(email, papel, "sql", {"colunas": cols, "linhas": linhas},
                            {"linhas": len(linhas), "cortado_no_limite": True, "nota": "resposta reduzida para caber em 100 KB"})
    return texto


# ======================================================================== claudebyte
def _cb():
    try:
        from claudebyte import servico
    except ImportError as e:
        raise Recusa(f"Claude-byte indisponível neste servidor ({e}).") from None
    return servico


def _cb_chamar(fn, *args, **kw):
    s = _cb()
    try:
        return getattr(s, fn)(*args, **kw)
    except s.ErroServico as e:
        raise Recusa(str(e)) from None


PROPOSTA = {"type": "object", "description": "{\"preset\": \"<id de claudebyte_listar_presets>\", \"campos\": {…}}. "
            "Ex.: {\"preset\": \"cronograma\", \"campos\": {\"codigo\": \"930\", \"planilha\": \"<link>\"}}"}


@ferramenta("claudebyte_listar_presets",
            "Modelos prontos de fonte do Claude-byte (cronograma, alocação individual e outros): campos que pedem, o "
            "que derivam sozinhos e o que conferem. Traz também o e-mail da conta de serviço que precisa ler as planilhas.")
def claudebyte_listar_presets(email, papel, a):
    return nc.envelope(email, papel, "claudebyte_presets", _cb_chamar("listar_presets"))


@ferramenta("claudebyte_listar_fontes",
            "Fontes cadastradas no Claude-byte (planilhas, Flowup, OData e as genéricas), com tipo, preset, schema, "
            "tabelas e se estão ativas. Filtros: texto, tipo ou preset, só ativas.",
            {"texto": S("Parte do nome, da planilha ou da tabela."), "tipo": S("Tipo ou preset (ex.: cronograma, sheets)."),
             "somente_ativas": B("Só as ativas."), "limite": I("Quantas (padrão 100, máximo 500).")})
def claudebyte_listar_fontes(email, papel, a):
    r = _cb_chamar("listar_fontes", texto=a.get("texto"), tipo=a.get("tipo"), somente_ativas=bool(a.get("somente_ativas")),
                   limite=_int(a, "limite", 100, maximo=500))
    vinc = papeis.agiliza_de("fonte", [f.get("nome") for f in r.get("fontes", []) if f.get("nome")])
    for f in r.get("fontes", []):
        if f.get("nome") in vinc:
            f["agiliza_numeros"] = vinc[f["nome"]]
    return nc.envelope(email, papel, "claudebyte_fontes", r)


@ferramenta("claudebyte_ver_resultado",
            "Resultado das últimas extrações de uma fonte do Claude-byte: tabelas, linhas, status e erros.",
            {"nome": S("Nome da fonte (de claudebyte_listar_fontes).")}, ["nome"])
def claudebyte_ver_resultado(email, papel, a):
    nome = _str(a, "nome", maximo=120)
    r = _cb_chamar("ver_resultado", nome)
    r["agiliza_numeros"] = papeis.agiliza_de("fonte", [nome]).get(nome, [])
    return nc.envelope(email, papel, "claudebyte_resultado", r)


@ferramenta("claudebyte_validar_fonte",
            "Confere uma fonte proposta sem gravar nada: acesso da conta de serviço à planilha (com o passo a passo para "
            "compartilhar), abas, código duplicado, MK em mais de uma planilha, datas fora do padrão. Cada conferência "
            "volta ok, aviso ou bloqueio.", {"proposta": PROPOSTA}, ["proposta"], quem=CONTRIB)
def claudebyte_validar_fonte(email, papel, a):
    if not isinstance(a.get("proposta"), dict):
        raise Recusa("proposta deve ser um objeto com preset e campos.")
    return nc.envelope(email, papel, "claudebyte_validacao", _cb_chamar("validar_fonte", a["proposta"]))


@ferramenta("claudebyte_cadastrar_fonte",
            "Cadastra uma fonte nova no Claude-byte (valida de novo e recusa com bloqueio) e, por padrão, já extrai. O dbt "
            "pega no próximo pipeline_transformacao (:30).",
            {"proposta": PROPOSTA, "trazer_agora": B("Extrair já (padrão true)."), "agiliza_numero": AGILIZA}, ["proposta"],
            leitura=False, quem=CONTRIB)
def claudebyte_cadastrar_fonte(email, papel, a):
    if not isinstance(a.get("proposta"), dict):
        raise Recusa("proposta deve ser um objeto com preset e campos.")
    num = _agiliza(a)
    r = _cb_chamar("cadastrar_fonte", a["proposta"], email, trazer_agora=a.get("trazer_agora", True) is not False)
    nome = (r.get("fonte") or {}).get("nome") if isinstance(r.get("fonte"), dict) else r.get("nome")
    if num and nome:
        with banco.dw() as c:
            papeis.vincular_agiliza(c, "fonte", nome, num, email)
        r["agiliza_numero"] = num
    return nc.envelope(email, papel, "claudebyte_cadastro", r)


@ferramenta("claudebyte_rodar_fonte", "Extrai uma fonte agora, fora do agendamento (de hora em hora).",
            {"nome": S("Nome da fonte.")}, ["nome"], leitura=False, quem=CONTRIB)
def claudebyte_rodar_fonte(email, papel, a):
    return nc.envelope(email, papel, "claudebyte_rodada", _cb_chamar("rodar_fonte", _str(a, "nome", maximo=120), email))


@ferramenta("claudebyte_desativar_fonte",
            "Para de extrair uma fonte (a entrada fica no cadastro como inativa e as tabelas ficam como estão).",
            {"nome": S("Nome da fonte."), "motivo": S("Por que desativar.")}, ["nome", "motivo"], leitura=False, quem=EQUIPE)
def claudebyte_desativar_fonte(email, papel, a):
    return nc.resposta(_cb_chamar("desativar_fonte", _str(a, "nome", maximo=120), email, _str(a, "motivo")))


@ferramenta("claudebyte_reativar_fonte", "Volta a extrair uma fonte desativada.",
            {"nome": S("Nome da fonte.")}, ["nome"], leitura=False, quem=EQUIPE)
def claudebyte_reativar_fonte(email, papel, a):
    return nc.resposta(_cb_chamar("reativar_fonte", _str(a, "nome", maximo=120), email))


@ferramenta("claudebyte_remover_fonte",
            "Tira do cadastro uma fonte criada pela tela ou pelo MCP (as que vieram do Airbyte só se desativam). Com "
            "apagar_tabelas = true, apaga também as tabelas dela no DW.",
            {"nome": S("Nome da fonte."), "apagar_tabelas": B("Apagar também as tabelas (padrão false).")}, ["nome"],
            leitura=False, quem=ADMIN, destrutiva=True)
def claudebyte_remover_fonte(email, papel, a):
    _confirmado(a)
    return nc.resposta(_cb_chamar("remover_fonte", _str(a, "nome", maximo=120), email, apagar_tabelas=a.get("apagar_tabelas") is True))


@ferramenta("claudebyte_ver_auditoria", "Quem cadastrou, mudou, rodou ou removeu fontes do Claude-byte, e quando.",
            {"fonte": S("Filtrar uma fonte."), "limite": I("Quantas (padrão 50).")}, quem=EQUIPE)
def claudebyte_ver_auditoria(email, papel, a):
    return nc.envelope(email, papel, "claudebyte_auditoria", _cb_chamar(
        "ver_auditoria", limite=_int(a, "limite", 50), fonte=a.get("fonte")))


# ======================================================================== dbt (contribuições)
@ferramenta("dbt_listar_modelos",
            "Modelos do projeto dbt do Meka DW, por pasta (camada e origem), marcando os que vieram de contribuição.")
def dbt_listar_modelos(email, papel, a):
    m = contrib.listar_modelos()
    return nc.envelope(email, papel, "dbt_modelos", m, {"total": len(m)})


@ferramenta("dbt_propor_modelo",
            "Propõe um modelo dbt novo (ou nova versão de uma contribuição): camada (stg, int, mart), domínio (vira o "
            "schema <camada>_<dominio>), nome com prefixo fct_/dim_/stg_/int_ (padrao_nomenclaturas.md), um SELECT e a "
            "descrição. Tabelas do projeto se leem pelo nome completo (ex.: mart_flowup.fct_tasks); Jinja só "
            "{{ ref('contrib_…') }} e {{ source('…','…') }}. O modelo é construído num schema de teste isolado; passando, "
            "vai para validação (gestao, por padrão) ou entra direto, conforme o papel de quem propôs.",
            {"camada": {"type": "string", "enum": ["stg", "int", "mart"]}, "dominio": S("Domínio em snake_case (ex.: gestao)."),
             "nome": S("Nome da tabela (ex.: fct_entregas_atrasadas)."), "sql": S("O SELECT do modelo."),
             "descricao": S("O que a tabela tem e para que serve (vai ao catálogo)."),
             "colunas": {"type": "array", "description": "Documentação das colunas: [{nome, descricao, testes: [not_null|unique]}].",
                         "items": {"type": "object"}}, "agiliza_numero": AGILIZA},
            ["camada", "dominio", "nome", "sql", "descricao"], leitura=False, quem=CONTRIB)
def dbt_propor_modelo(email, papel, a):
    return nc.resposta(contrib.propor(email, a.get("camada"), a.get("dominio"), a.get("nome"), a.get("sql"),
                                      a.get("descricao"), a.get("colunas"), _agiliza(a)))


@ferramenta("dbt_listar_propostas",
            "Propostas de modelo dbt: testando, falhou, aguardando (validação), aplicada, recusada, substituida.",
            {"estado": {"type": "string", "enum": ["testando", "falhou", "aguardando", "aplicada", "recusada", "substituida"]},
             "limite": I("Quantas (padrão 50).")})
def dbt_listar_propostas(email, papel, a):
    p = contrib.listar(a.get("estado"), _int(a, "limite", 50, maximo=200))
    return nc.envelope(email, papel, "dbt_propostas", p, {"total": len(p)})


@ferramenta("dbt_ver_proposta",
            "Uma proposta de modelo dbt completa: SQL, documentação, resultado do teste isolado (fim do log do dbt e "
            "linhas construídas), quem precisa validar e a decisão.", {"id": I("Id da proposta.")}, ["id"])
def dbt_ver_proposta(email, papel, a):
    pr = contrib.ver(_int(a, "id", 0, minimo=1, maximo=10**9))
    regra = papeis.regra_validacao(pr["papel_autor"])
    return nc.envelope(email, papel, "dbt_proposta", pr, {"id": pr["id"], "estado": pr["estado"],
                       "validacao": {"exige": pr["exige_validacao"], "aprovadores": regra["aprovadores"]},
                       "voce_pode_aprovar": pr["por"] != email and papeis.pode_aprovar(email, pr["papel_autor"])})


@ferramenta("dbt_aprovar_proposta",
            "Aprova uma proposta que passou no teste e aguarda validação: o modelo entra no projeto dbt do Meka DW e é "
            "construído já e a cada pipeline_transformacao. Quem propôs não aprova a própria.",
            {"id": I("Id da proposta."), "confirm": CONFIRM}, ["id", "confirm"], leitura=False, quem=CONTRIB)
def dbt_aprovar_proposta(email, papel, a):
    _confirmado(a)
    return nc.resposta(contrib.aprovar(email, _int(a, "id", 0, minimo=1, maximo=10**9)))


@ferramenta("dbt_recusar_proposta", "Recusa uma proposta (ou desiste da sua), com o motivo; o schema de teste é apagado.",
            {"id": I("Id da proposta."), "motivo": S("Motivo.")}, ["id", "motivo"], leitura=False, quem=CONTRIB)
def dbt_recusar_proposta(email, papel, a):
    return nc.resposta(contrib.recusar(email, _int(a, "id", 0, minimo=1, maximo=10**9), _str(a, "motivo")))


# ======================================================================== admin (governança de acesso)
@ferramenta("admin_listar",
            "Quem tem acesso ao Meka DW e com que papel (admin, elevado, gestao, leitor), equipe (dataops, "
            "ciberseguranca), quem é validador da gestão, "
            "e a regra de validação de propostas dbt por papel.", quem=EQUIPE)
def admin_listar(email, papel, a):
    return nc.envelope(email, papel, "papeis", {"pessoas": papeis.listar(), "validacao": papeis.validacao()})


@ferramenta("admin_ver_historico", "Histórico de concessões e revogações de papel (e mudanças da regra de validação).",
            {"email": S("Filtrar uma pessoa."), "limite": I("Quantas (padrão 50).")}, quem=EQUIPE)
def admin_ver_historico(email, papel, a):
    return nc.envelope(email, papel, "historico_papeis", papeis.historico(_str(a, "email", False, 200), _int(a, "limite", 50, maximo=200)))


@ferramenta("admin_ver_auditoria",
            "Auditoria do MCP do Meka DW: cada chamada (pessoa, ferramenta, argumentos sem segredo, desfecho) e cada "
            "consentimento OAuth. Filtros: pessoa, ferramenta, desfecho, dias.",
            {"email": S("Pessoa."), "ferramenta": S("Ferramenta."), "desfecho": {"type": "string", "enum": ["ok", "recusa", "erro"]},
             "dias": I("Últimos N dias (padrão 7)."), "limite": I("Quantas (padrão 100, máximo 200).")}, quem=EQUIPE)
def admin_ver_auditoria(email, papel, a):
    return nc.envelope(email, papel, "auditoria", auditoria.listar(a.get("email"), a.get("ferramenta"), a.get("desfecho"),
                                                                   _int(a, "dias", 7, maximo=400), _int(a, "limite", 100, maximo=200)))


@ferramenta("admin_conceder",
            "Concede ou muda o papel de uma pessoa no Meka DW: admin (tudo, inclusive papéis), elevado (tudo menos "
            "papéis), gestao (fontes novas e propostas dbt) ou leitor. Vale na hora para o site, o Airflow e o MCP. "
            "Uma pessoa nova também precisa entrar no grupo do sistema dw no Meka Gateway.",
            {"email": S("E-mail Google da casa."), "papel": {"type": "string", "enum": ["admin", "elevado", "gestao", "leitor"]},
             "motivo": S("Por que (fica no histórico)."), "agiliza_numero": AGILIZA, "confirm": CONFIRM},
            ["email", "papel", "motivo", "confirm"], leitura=False, quem=ADMIN)
def admin_conceder(email, papel, a):
    _confirmado(a)
    return nc.resposta(papeis.conceder(email, _str(a, "email", maximo=200), _str(a, "papel", maximo=20), _str(a, "motivo"),
                                       _agiliza(a)))


@ferramenta("admin_definir_equipes",
            "Define as equipes de uma pessoa com papel elevado ou admin: dataops e/ou ciberseguranca. A equipe é rótulo "
            "(cada uma tem o seu grupo no Meka Gateway); o que a pessoa pode fazer no DW vem do papel.",
            {"email": S("E-mail."), "equipes": {"type": "array", "items": {"type": "string", "enum": ["dataops", "ciberseguranca"]}},
             "motivo": S("Por que."), "confirm": CONFIRM}, ["email", "equipes", "motivo", "confirm"], leitura=False, quem=ADMIN)
def admin_definir_equipes(email, papel, a):
    _confirmado(a)
    if not isinstance(a.get("equipes"), list):
        raise Recusa("equipes deve ser uma lista (vazia tira a pessoa das equipes).")
    return nc.resposta(papeis.definir_equipes(email, _str(a, "email", maximo=200), [str(x) for x in a["equipes"]], _str(a, "motivo")))


@ferramenta("admin_revogar",
            "Tira todo o acesso de uma pessoa ao Meka DW: sai da lista do site, é desativada no Airflow e perde as conexões "
            "MCP. O sistema nunca fica sem admin.",
            {"email": S("E-mail."), "motivo": S("Por que (fica no histórico).")}, ["email", "motivo"],
            leitura=False, quem=ADMIN, destrutiva=True)
def admin_revogar(email, papel, a):
    _confirmado(a)
    return nc.resposta(papeis.revogar(email, _str(a, "email", maximo=200), _str(a, "motivo")))


@ferramenta("admin_configurar_validacao",
            "Define, por papel (gestao, elevado, admin), se as propostas de modelo dbt exigem validação e quem pode "
            "aprovar: papéis admin, elevado, gestao e/ou validador_gestao (pessoas marcadas com admin_marcar_validador). "
            "Padrão até a decisão da Vanessa: gestao exige, aprovada por admin ou elevado.",
            {"papel": {"type": "string", "enum": ["gestao", "elevado", "admin"]}, "exige_validacao": B("Exige validação?"),
             "aprovadores": {"type": "array", "items": {"type": "string", "enum": ["admin", "elevado", "gestao", "validador_gestao"]}},
             "motivo": S("Por que."), "confirm": CONFIRM}, ["papel", "exige_validacao", "aprovadores", "motivo", "confirm"],
            leitura=False, quem=ADMIN)
def admin_configurar_validacao(email, papel, a):
    _confirmado(a)
    if not isinstance(a.get("exige_validacao"), bool) or not isinstance(a.get("aprovadores"), list):
        raise Recusa("exige_validacao (true/false) e aprovadores (lista) são obrigatórios.")
    return nc.resposta(papeis.configurar_validacao(email, _str(a, "papel", maximo=20), a["exige_validacao"],
                                                   [str(x) for x in a["aprovadores"]], _str(a, "motivo")))


@ferramenta("admin_marcar_validador",
            "Marca (ou desmarca) uma pessoa como validadora da gestão (validador_gestao): ela aprova propostas dbt quando "
            "a regra de validação incluir validador_gestao.",
            {"email": S("E-mail."), "validador": B("true marca, false desmarca."), "motivo": S("Por que."), "confirm": CONFIRM},
            ["email", "validador", "motivo", "confirm"], leitura=False, quem=ADMIN)
def admin_marcar_validador(email, papel, a):
    _confirmado(a)
    if not isinstance(a.get("validador"), bool):
        raise Recusa("validador deve ser true ou false.")
    return nc.resposta(papeis.marcar_validador(email, _str(a, "email", maximo=200), a["validador"], _str(a, "motivo")))


POR_NOME = {t["name"]: t for t in TOOLS}


def executar(email: str, nome: str, args: dict) -> str:
    """Roda `nome` como `email`. Recusa (papeis.Recusa) vira isError; KeyError = ferramenta desconhecida."""
    papel = papeis.papel_de(email)
    if not papel:
        raise Recusa(papeis.orientar_agiliza("leitor (ou maior)", f"{nome}: a sua conta ainda não tem papel no Meka DW, e"))
    if papel not in PERMISSAO[nome]:
        minimo = next(p for p in ("leitor", "gestao", "elevado", "admin") if p in PERMISSAO[nome])
        raise Recusa(papeis.orientar_agiliza(minimo, f"{nome} (o seu papel hoje é {papel}), e"))
    if not isinstance(args, dict):
        raise Recusa("Os argumentos devem ser um objeto JSON.")
    extras = set(args) - set(POR_NOME[nome]["inputSchema"]["properties"])
    if extras:
        raise Recusa(f"Argumento desconhecido: {', '.join(sorted(extras))}.")
    for k in POR_NOME[nome]["inputSchema"]["required"]:
        if args.get(k) is None:
            raise Recusa(f"Argumento obrigatório ausente: {k}.")
    return _H[nome](email, papel, args)
