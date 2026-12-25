"""Linhagem do Meka DW no Claude-Metadata: de tabela e de coluna, da fonte do Claude-byte ao consumidor.

Quatro origens de verdade, cada uma com o grau de certeza dito em cada aresta (`exata`):

1. Fontes do Claude-byte (fontes.yaml): planilha e aba do Google, tabela do Flowup, entidade OData, API, CSV.
   Cabeçalho da aba -> coluna raw pela mesma regra do extrator (destino.nome_airbyte): exata quando a aba tem a
   lista de colunas no fontes.yaml; sem a lista, o cabeçalho original não é conhecido e a aresta fica inferida.
2. Modelos dbt compilados: o SQL é lido com sqlglot e cada coluna de saída é seguida por CTE, subconsulta, LATERAL,
   JOIN e UNION até a coluna da tabela física. Exata. "direta" quando só passa (cast, coalesce), "transformada"
   quando há conta ou regra (case, regexp, agregação).
3. Modelos que copiam um schema inteiro com DDL no Jinja (planilhas_raw, planilhas_stg, planilhas_mart, flowup_mart,
   mmgp_mart): não se compilam (a compilação executaria o DROP/CREATE); a regra do modelo (mesma tabela, mesma
   coluna) é aplicada sobre o que existe no banco. Exata pela regra.
4. Consumidores: a Planilha de Gestão (abas e MAPA_MANUAL lidos da DAG sheets_planilha_gestao, cabeçalho casado
   pela regra dela), o Power BI declarado em consumidores.yml e a conexão direta do Power BI (inferida).

O grafo é um JSON (linhagem.json) que a tela e o MCP leem; consultar() é a pergunta dos dois.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict, deque

try:
    import sqlglot
    from sqlglot import exp
except ImportError:  # sem sqlglot só a linhagem por regra e por nome; o aviso sai no grafo
    sqlglot = None
    exp = None


class ErroLinhagem(Exception):
    pass


AIRBYTE = re.compile(r"^_airbyte_")


# ============================================================ nomes
def nome_airbyte(texto: str) -> str:
    """Mesma regra de claudebyte/destino.py (copiada para não depender do pacote do extrator)."""
    t = re.sub(r"[ \t]*\n[ \t]*", " ", texto)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Za-z0-9_]", "_", t)
    if t[:1].isdigit():
        t = "_" + t
    return t[:63]


def normalizar_gestao(nome: str) -> str:
    """Regra de casamento cabeçalho x coluna da DAG sheets_planilha_gestao (normalizar)."""
    s = unicodedata.normalize("NFKD", str(nome))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^0-9A-Za-z]+", "_", s.upper())
    return s.strip("_")


def grupo_de(no_id: str) -> str:
    """Chave para juntar na tela tabelas irmãs: mk123_ -> mkXXX_, <pessoa>_BANCO_BI -> <pessoa>_BANCO_BI."""
    g = re.sub(r"(?i)(^|[./:])mk[0-9]+", lambda m: m.group(1) + "mkXXX", no_id)
    g = re.sub(r"([./])[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*?_BANCO_BI$", r"\1<pessoa>_BANCO_BI", g)
    g = re.sub(r"^fonte:sheets:[^/]+/BANCO_BI$", "fonte:sheets:<pessoa>/BANCO_BI", g)
    return g


def camada(no_id: str) -> str:
    if no_id.startswith("fonte:"):
        return "fonte"
    if no_id.startswith("consumidor:"):
        return "consumidor"
    s = no_id.split(".", 1)[0]
    for c in ("raw", "stg", "int", "mart"):
        if s.startswith(c + "_") or s == c:
            return c
    return "public" if s == "public" else "outro"


# ============================================================ coluna por modelo (sqlglot)
def _desembrulha(q):
    while isinstance(q, (exp.Subquery, exp.Paren)):
        q = q.this
    return q


def _nome_proj(p) -> str:
    if isinstance(p, exp.Alias):
        return p.alias
    return p.alias_or_name


def _eh_star(p) -> bool:
    return isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))


_PASSA = (exp.Cast, exp.TryCast, exp.Paren, exp.Alias, exp.Coalesce, exp.Trim) if exp else ()


def _tipo(expr) -> str:
    """direta: a coluna só passa (cast, coalesce com literal, trim); transformada: há regra ou conta."""
    cols = list(expr.find_all(exp.Column))
    if len(cols) != 1:
        return "transformada"
    for n in expr.walk():
        if isinstance(n, (exp.Column, exp.Identifier, exp.Literal, exp.DataType, exp.Null, exp.Boolean)) or isinstance(n, _PASSA):
            continue
        if isinstance(n, exp.DataTypeParam):
            continue
        return "transformada"
    return "direta"


class _Resolvedor:
    def __init__(self, sql: str, conhecidas: dict[str, list[str]]):
        self.arv = sqlglot.parse_one(sql, read="postgres")
        self.ctes = {c.alias_or_name.lower(): c.this for c in self.arv.find_all(exp.CTE)}
        self.conhecidas = {k.lower(): v for k, v in conhecidas.items()}
        self.memo: dict = {}

    def fisicas(self) -> set[str]:
        out = set()
        for t in self.arv.find_all(exp.Table):
            if not t.db and t.name.lower() in self.ctes:
                continue
            if not t.name:
                continue
            out.add(self._fqn(t))
        return out

    def _fqn(self, t) -> str:
        return f"{t.db}.{t.name}" if t.db else t.name

    def _fontes(self, sel) -> dict:
        out = {}
        srcs = []
        if sel.args.get("from"):
            srcs.append(sel.args["from"].this)
        for j in sel.args.get("joins") or []:
            srcs.append(j.this)
        for s in srcs:
            alias = (s.alias_or_name or "").lower()
            if isinstance(s, exp.Lateral):
                alias = (s.alias or s.alias_or_name or "").lower()
                s = s.this
            if isinstance(s, exp.Table):
                if not s.db and s.name.lower() in self.ctes:
                    out[alias or s.name.lower()] = ("q", self.ctes[s.name.lower()])
                else:
                    out[alias or s.name.lower()] = ("t", self._fqn(s))
            elif isinstance(s, (exp.Subquery, exp.Paren)):
                out[alias] = ("q", s.this)
        return out

    def _ramos(self, q):
        q = _desembrulha(q)
        if isinstance(q, exp.Union):
            return self._ramos(q.left) + self._ramos(q.right)
        return [q]

    def saida(self, q) -> list[str]:
        q = _desembrulha(q)
        if isinstance(q, exp.Union):
            return self.saida(self._ramos(q)[0])
        if not isinstance(q, exp.Select):
            return []
        out = []
        for p in q.expressions:
            if _eh_star(p):
                for alias, (k, v) in self._fontes(q).items():
                    if isinstance(p, exp.Column) and p.table and p.table.lower() != alias:
                        continue
                    out += self.conhecidas.get(v.lower(), []) if k == "t" else self.saida(v)
            else:
                out.append(_nome_proj(p))
        return out

    @staticmethod
    def _acha(nomes: list[str], col: str) -> str | None:
        if col in nomes:
            return col
        low = [n for n in nomes if n.lower() == col.lower()]
        return low[0] if low else None

    def _de_fonte(self, fonte, col) -> set:
        k, v = fonte
        if k == "t":
            nomes = self.conhecidas.get(v.lower())
            real = self._acha(nomes, col) if nomes else col
            return {(v, real or col, "direta")} if (real or nomes is None) else set()
        return self.resolver(v, col)

    def resolver(self, q, col: str, idx: int | None = None) -> set:
        q = _desembrulha(q)
        chave = (id(q), col, idx)
        if chave in self.memo:
            return self.memo[chave]
        self.memo[chave] = set()  # corta ciclo
        res: set = set()
        if isinstance(q, exp.Union):
            ramos = self._ramos(q)
            if idx is None:
                nomes = self.saida(ramos[0])
                real = self._acha(nomes, col)
                idx = nomes.index(real) if real else None
            if idx is not None:
                for r in ramos:
                    res |= self.resolver(r, None, idx)
        elif isinstance(q, exp.Select):
            fontes = self._fontes(q)
            alvo = None
            if idx is not None:
                if idx < len(q.expressions) and not any(_eh_star(p) for p in q.expressions[: idx + 1]):
                    alvo = q.expressions[idx]
            else:
                nomes = [(_nome_proj(p), p) for p in q.expressions if not _eh_star(p)]
                real = self._acha([n for n, _ in nomes], col)
                alvo = next((p for n, p in nomes if n == real), None) if real else None
            if alvo is not None:
                tipo = _tipo(alvo)
                for c in alvo.find_all(exp.Column):
                    if isinstance(c.this, exp.Star):
                        continue
                    cands = [fontes[c.table.lower()]] if c.table and c.table.lower() in fontes else list(fontes.values())
                    achou = set()
                    for f in cands:
                        achou |= self._de_fonte(f, c.name)
                        if achou and not c.table:
                            break
                    res |= {(t, cc, "transformada" if tipo == "transformada" or k == "transformada" else "direta")
                            for t, cc, k in achou}
            elif col is not None:
                for p in q.expressions:
                    if not _eh_star(p):
                        continue
                    for alias, f in fontes.items():
                        if isinstance(p, exp.Column) and p.table and p.table.lower() != alias:
                            continue
                        res |= self._de_fonte(f, col)
        self.memo[chave] = res
        return res


def colunas_do_modelo(sql: str, colunas_saida: list[str], conhecidas: dict[str, list[str]]) -> dict:
    """Para cada coluna de saída do modelo, as colunas físicas de onde ela vem: [(tabela, coluna, tipo)]."""
    if sqlglot is None:
        raise ErroLinhagem("sqlglot não instalado")
    r = _Resolvedor(sql, conhecidas)
    out = {}
    for c in colunas_saida:
        out[c] = sorted(r.resolver(r.arv, c))
    return {"tabelas": r.fisicas(), "colunas": out}


# ============================================================ grafo
class _Grafo:
    def __init__(self, inventario):
        self.inv = inventario
        self.nos: dict[str, dict] = {}
        self.arestas: dict[tuple, dict] = {}
        self.cols: dict[tuple, list] = {}
        self.avisos: list[str] = []

    def no(self, nid, **kw):
        n = self.nos.get(nid)
        if not n:
            n = self.nos[nid] = {"id": nid, "tipo": camada(nid), "rotulo": kw.pop("rotulo", nid), "grupo": grupo_de(nid),
                                 "colunas": list(self.inv.get(nid, []))}
        for k, v in kw.items():
            if v is not None:
                n[k] = v
        return n

    def aresta(self, de, para, por, exata=True, nota=None):
        self.no(de)
        self.no(para)
        a = self.arestas.setdefault((de, para), {"de": de, "para": para, "por": por, "exata": exata})
        if nota:
            a["nota"] = nota

    def col(self, de, cde, para, cpara, tipo="direta", exata=True):
        if AIRBYTE.match(cde) or AIRBYTE.match(cpara):
            return
        for nid, c in ((de, cde), (para, cpara)):
            n = self.no(nid)
            if c not in n["colunas"]:
                n["colunas"].append(c)
        self.cols[(de, cde, para, cpara)] = [de, cde, para, cpara, tipo, exata]


def _fontes_claudebyte(g: _Grafo, cfg: dict) -> None:
    for f in cfg.get("sheets") or []:
        url = f"https://docs.google.com/spreadsheets/d/{f['spreadsheet_id']}/edit" if f.get("spreadsheet_id") else None
        for a in f.get("abas") or []:
            aba = a if isinstance(a, str) else a["aba"]
            tab = (a.get("tabela") if isinstance(a, dict) else None) or nome_airbyte(f.get("prefixo", "") + aba)
            destino = f"{f.get('schema', 'public')}.{tab}"
            fid = f"fonte:sheets:{f['nome']}/{aba}"
            g.no(fid, rotulo=f"Planilha {f['nome']} · aba {aba}", url=url, aba=aba, sistema="Google Sheets",
                 ativa=f.get("ativo", True), colunas=[])
            g.aresta(fid, destino, "claudebyte_sheets")
            cab = a.get("colunas") if isinstance(a, dict) else None
            if cab:
                for h in cab:
                    g.col(fid, h, destino, nome_airbyte(h), "direta", True)
            else:
                for c in g.inv.get(destino, []):
                    g.col(fid, c, destino, c, "direta", False)
    secoes = []
    if cfg.get("flowup"):
        fl = cfg["flowup"]
        for t in fl.get("tabelas", []):
            secoes.append((f"fonte:flowup:{t}", f"Flowup (MySQL) · {t}", "MySQL",
                           f"{fl.get('schema', 'raw_flowup')}.{fl.get('prefixo', '')}{t.lower()}", "claudebyte_flowup"))
    for o in cfg.get("odata") or []:
        secoes.append((f"fonte:odata:{o['nome']}", f"OData · {o['nome']}", "OData", f"{o['schema']}.{o['tabela']}", "claudebyte_odata"))
    for f in cfg.get("fontes") or []:
        tipo = f.get("tipo", "fonte")
        alvos = ([f"{f['schema']}.{f.get('prefixo', '')}{t.lower()}" for t in f.get("tabelas", [])] if tipo == "mysql"
                 else [f"{f['schema']}.{f['tabela']}"] if f.get("tabela") else [])
        for alvo in alvos:
            sufixo = "" if len(alvos) == 1 else f" · {alvo.split('.', 1)[1]}"
            secoes.append((f"fonte:{tipo}:{f['nome']}{sufixo.replace(' · ', '/')}", f"{tipo} · {f['nome']}{sufixo}", tipo,
                           alvo, "claudebyte_fontes"))
    for fid, rot, sist, destino, por in secoes:
        g.no(fid, rotulo=rot, sistema=sist, colunas=[])
        g.aresta(fid, destino, por)
        for c in g.inv.get(destino, []):
            g.col(fid, c, destino, c, "direta", True)


def _modelos(g: _Grafo, modelos: list[dict]) -> None:
    for m in modelos:
        rel = m["relacao"]
        saida = g.inv.get(rel) or []
        tipo_no = "contrib" if "/contrib/" in (m.get("caminho") or "") else None
        g.no(rel, modelo=m["modelo"], **({"tipo": "contrib"} if tipo_no else {}))
        try:
            r = colunas_do_modelo(m["sql"], saida, g.inv)
        except Exception as e:  # noqa: BLE001 - um modelo ruim não derruba a linhagem inteira
            g.avisos.append(f"{m['modelo']}: SQL não lido ({type(e).__name__}); só a tabela, por nome")
            for t in re.findall(r'"?([a-z_][a-z0-9_]*)"?\."([^"]+)"', m["sql"], flags=re.I):
                fqn = f"{t[0]}.{t[1]}"
                if fqn in g.inv and fqn != rel:
                    g.aresta(fqn, rel, m["modelo"], exata=False, nota="SQL não lido; inferido do texto")
            continue
        for t in r["tabelas"]:
            if t != rel:
                g.aresta(t, rel, m["modelo"])
        for c, origens in r["colunas"].items():
            for t, ct, k in origens:
                if t != rel:
                    g.col(t, ct, rel, c, k, True)


def _copias(g: _Grafo, copias: list[dict]) -> None:
    por_schema = defaultdict(dict)
    for fqn in g.inv:
        s, t = fqn.split(".", 1)
        por_schema[s][t] = fqn
    for r in copias:
        excl = re.compile(r["excluir"]) if r.get("excluir") else None
        for t, para in por_schema.get(r["para"], {}).items():
            de = por_schema.get(r["de"], {}).get(t)
            if not de or (excl and excl.search(t)):
                continue
            g.aresta(de, para, r["modelo"])
            cols_de = set(g.inv[de])
            for c in g.inv[para]:
                if c in cols_de:
                    g.col(de, c, para, c, r.get("tipo", "direta"), True)


def _consumidores(g: _Grafo, cons: dict) -> None:
    pg = cons.get("planilha_gestao") or {}
    url = f"https://docs.google.com/spreadsheets/d/{pg['spreadsheet_id']}/edit" if pg.get("spreadsheet_id") else None
    for aba, (s, t) in (pg.get("abas") or {}).items():
        de, cid = f"{s}.{t}", f"consumidor:planilha_gestao/{aba}"
        g.no(cid, rotulo=f"Planilha de Gestão · aba {aba}", url=url, aba=aba, sistema="Google Sheets", colunas=[])
        g.aresta(de, cid, pg.get("dag", "sheets_planilha_gestao"), nota=pg.get("nota"))
        manual = (pg.get("mapa_manual") or {}).get(aba, {})
        cols = g.inv.get(de, [])
        por_norm = {normalizar_gestao(c): c for c in cols}
        cab = (pg.get("cabecalhos") or {}).get(aba)
        if cab:  # cabeçalho conhecido: a regra da DAG decide, coluna por coluna
            for h in cab:
                c = manual.get(h) or por_norm.get(normalizar_gestao(h))
                if c and c in cols:
                    g.col(de, c, cid, h, "direta", True)
        else:    # sem o cabeçalho: o que o MAPA_MANUAL diz é exato, o resto é o próprio nome (inferido)
            inv_manual = {v: k for k, v in manual.items()}
            for c in cols:
                if c in inv_manual:
                    g.col(de, c, cid, inv_manual[c], "direta", True)
                else:
                    g.col(de, c, cid, c, "direta", False)
    cobertos = set(cons.get("_powerbi_cobertos") or [])
    for p in cons.get("powerbi") or []:
        if p["dataset"] in cobertos:   # o scanner já trouxe este conjunto de dados, com a origem de verdade
            continue
        cid = f"consumidor:powerbi/{p['dataset']}/{p['tabela']}"
        origem = "consumidor:" + p["le"] if not p["le"].startswith(("consumidor:", "fonte:")) and "/" in p["le"] else p["le"]
        g.no(cid, rotulo=f"Power BI · {p['dataset']} · {p['tabela']}", sistema="Power BI", colunas=[])
        exata = p.get("exata", True)
        g.aresta(origem, cid, "Power BI (Power Query)", exata=exata, nota=p.get("nota"))
        conhecidas = set(g.nos[origem]["colunas"])
        for c in p.get("colunas") or []:
            alvo = c if c in conhecidas else next((x for x in conhecidas if normalizar_gestao(x) == normalizar_gestao(c)), None)
            if alvo:
                g.col(origem, alvo, cid, c, "direta", exata)
    pd = cons.get("powerbi_direto") or {}
    if pd.get("schemas") and not cobertos:   # inferência só enquanto o scanner não trouxe o modelo
        cid = "consumidor:powerbi_direto"
        g.no(cid, rotulo="Power BI · conexão direta (dw_leitura)", sistema="Power BI", colunas=[])
        for fqn in g.inv:
            if fqn.split(".", 1)[0] in pd["schemas"]:
                g.aresta(fqn, cid, "dw_leitura", exata=False, nota=pd.get("nota", "inferido: o schema é lido pelo Power BI"))


def _pbi_id(ds: str, tabela: str) -> str:
    return f"consumidor:powerbi/{ds}/{tabela}"


def _powerbi(g: _Grafo, modelo: dict, cons: dict) -> None:
    """Modelo semântico do Power BI lido pelo scanner (powerbi.py): tabelas, medidas com o DAX e a origem no Power Query.

    Cada tabela do Power BI é um nó; as medidas e colunas calculadas entram como colunas dele, ligadas às colunas
    que o DAX cita (transformada). A origem sai do Power Query: tabela do DW, aba da Planilha de Gestão (pelo nome
    ou pelo gid de consumidores.yml), planilha do Claude-byte ou, fora disso, uma planilha lida direto pelo Power BI.
    """
    gids = {str(k): v for k, v in (cons.get("powerbi_gids") or {}).items()}
    gestao = set(cons.get("powerbi_planilhas_gestao") or [])
    pg = (cons.get("planilha_gestao") or {}).get("spreadsheet_id")
    if pg:
        gestao.add(pg)
    fontes_sheets = {}
    for nid, n in g.nos.items():
        if nid.startswith("fonte:sheets:") and n.get("url"):
            m = re.search(r"/d/([A-Za-z0-9_-]+)", n["url"])
            if m:
                fontes_sheets[(m.group(1), n.get("aba"))] = nid

    def origem_no(o: dict, ds: dict) -> tuple[str | None, bool, str | None]:
        if o["tipo"] == "dw":
            alvo = o["tabela"] if o["tabela"] in g.inv else next((f for f in g.inv if f.lower() == o["tabela"].lower()), None)
            if alvo:
                return alvo, o.get("exata", True), o.get("nota")
            g.avisos.append(f"Power BI {ds['nome']}: lê {o['tabela']}, que não está no banco")
            return None, False, None
        if o["tipo"] == "sheets":
            aba = o.get("aba") or gids.get(str(o.get("gid") or ""))
            if o["planilha"] in gestao and aba:
                return f"consumidor:planilha_gestao/{aba}", o.get("exata", True), None
            if (o["planilha"], aba) in fontes_sheets:
                return fontes_sheets[(o["planilha"], aba)], o.get("exata", True), None
            nid = f"fonte:sheets:{o['planilha'][:12]}/{aba or 'gid ' + str(o.get('gid') or '?')}"
            g.no(nid, rotulo=f"Planilha {o['planilha'][:12]}… · aba {aba or o.get('gid') or '?'}", sistema="Google Sheets",
                 url=f"https://docs.google.com/spreadsheets/d/{o['planilha']}/edit", aba=aba, colunas=[],
                 nota="lida direto pelo Power BI, fora do Meka DW")
            return nid, o.get("exata", True), "planilha lida direto pelo Power BI, fora do Meka DW"
        nid = f"fonte:powerbi:{o.get('conector', 'outro')}"
        g.no(nid, rotulo=f"Power BI · conector {o.get('conector', '?')}", sistema=o.get("conector"), colunas=[])
        return nid, False, "fonte externa ao Meka DW"

    for ds in modelo.get("datasets") or []:
        for t in ds["tabelas"]:
            cid = _pbi_id(ds["nome"], t["nome"])
            g.no(cid, rotulo=f"Power BI · {ds['nome']} · {t['nome']}", sistema="Power BI", colunas=[],
                 dataset=ds["nome"], dataset_hash=ds["hash"], medidas=t["medidas"], calculadas=t["calculadas"],
                 relatorios=sorted({r["nome"] for r in ds.get("relatorios", []) if r.get("nome")}), oculta=t.get("oculta") or None)
            for c in t["colunas"]:
                if c["nome"] not in g.nos[cid]["colunas"]:
                    g.nos[cid]["colunas"].append(c["nome"])
            for mn in t["medidas"]:
                if mn not in g.nos[cid]["colunas"]:
                    g.nos[cid]["colunas"].append(mn)
            for o in t.get("origens") or []:
                de, exata, nota = origem_no(o, ds)
                if not de:
                    continue
                g.aresta(de, cid, "Power BI (Power Query)", exata=exata, nota=nota)
                conhecidas = g.nos[de]["colunas"]
                por_norm = {normalizar_gestao(x): x for x in conhecidas}
                for c in t["colunas"]:
                    if c["nome"] in t["calculadas"]:
                        continue
                    alvo = c["nome"] if c["nome"] in conhecidas else por_norm.get(normalizar_gestao(c["nome"]))
                    if alvo:
                        g.col(de, alvo, cid, c["nome"], "direta", exata)
        for t in ds["tabelas"]:
            cid = _pbi_id(ds["nome"], t["nome"])
            for nome, expr in list(t["calculadas"].items()) + list(t["medidas"].items()):
                for tr, cr in _refs_dax(expr, t["nome"], ds):
                    de = _pbi_id(ds["nome"], tr)
                    if de == cid and cr == nome:
                        continue
                    if de != cid:
                        g.aresta(de, cid, "Power BI (DAX)")
                    g.col(de, cr, cid, nome, "transformada", True)


def _refs_dax(expr, tabela, ds):
    import powerbi   # mesmo diretório (catalogo/)
    return powerbi.refs_dax(expr, tabela, ds)


def montar(inventario: dict[str, list[str]], modelos: list[dict], fontes: dict, copias: list[dict],
           consumidores: dict, gerado_em: str | None = None, powerbi_modelo: dict | None = None) -> dict:
    g = _Grafo(inventario)
    if sqlglot is None:
        g.avisos.append("sqlglot ausente: linhagem de coluna dos modelos dbt não calculada")
    _fontes_claudebyte(g, fontes or {})
    _copias(g, copias or [])
    _modelos(g, modelos or [])
    cons = dict(consumidores or {})
    if powerbi_modelo and powerbi_modelo.get("datasets"):
        cons["_powerbi_cobertos"] = [d["nome"] for d in powerbi_modelo["datasets"]]
    _consumidores(g, cons)
    if powerbi_modelo and powerbi_modelo.get("datasets"):
        _powerbi(g, powerbi_modelo, cons)
    return {"gerado_em": gerado_em, "nos": g.nos, "arestas": list(g.arestas.values()),
            "arestas_coluna": list(g.cols.values()), "avisos": g.avisos}


# ============================================================ consulta (tela e MCP)
def achar_tabela(grafo: dict, tabela: str) -> tuple[str | None, list[str]]:
    t = tabela.strip()
    if t in grafo["nos"]:
        return t, []
    low = t.lower()
    exatas = [n for n in grafo["nos"] if n.lower() == low]
    if len(exatas) == 1:
        return exatas[0], []
    pelo_nome = [n for n in grafo["nos"] if n.lower().rsplit(".", 1)[-1] == low or n.lower().rsplit("/", 1)[-1] == low]
    if len(pelo_nome) == 1:
        return pelo_nome[0], []
    parcial = pelo_nome or [n for n in grafo["nos"] if low in n.lower()]
    return None, sorted(parcial)[:50]


def _indices(grafo: dict) -> dict:
    idx = grafo.get("_idx")
    if idx:
        return idx
    tf, tt = defaultdict(list), defaultdict(list)
    for a in grafo["arestas"]:
        tf[a["de"]].append(a)
        tt[a["para"]].append(a)
    cf, ct = defaultdict(list), defaultdict(list)
    for c in grafo["arestas_coluna"]:
        cf[(c[0], c[1])].append(c)
        ct[(c[2], c[3])].append(c)
    idx = grafo["_idx"] = {"tf": tf, "tt": tt, "cf": cf, "ct": ct}
    return idx


def consultar(grafo: dict, tabela: str, coluna: str | None = None, direcao: str = "ambas") -> dict:
    """Linhagem de uma tabela (sem coluna) ou de uma coluna, para trás, para frente ou nos dois sentidos.

    Devolve os nós alcançados com a distância (negativa para trás), as arestas de tabela percorridas e, com coluna,
    cada coluna alcançada com o tipo e a exatidão do caminho (exata só se todos os passos forem exatos)."""
    if direcao not in ("tras", "frente", "ambas"):
        raise ErroLinhagem("direcao deve ser tras, frente ou ambas")
    nid, cands = achar_tabela(grafo, tabela)
    if not nid:
        return {"tabela": None, "candidatas": cands, "nivel": "coluna" if coluna else "tabela"}
    idx = _indices(grafo)
    sentidos = [s for s in ("tras", "frente") if direcao in (s, "ambas")]
    nos = {nid: 0}
    arestas = []
    colunas = []
    if coluna is None:
        for s in sentidos:
            fila, vistos = deque([(nid, 0)]), {nid}
            while fila:
                atual, d = fila.popleft()
                for a in (idx["tt"] if s == "tras" else idx["tf"]).get(atual, []):
                    viz = a["de"] if s == "tras" else a["para"]
                    arestas.append(a)
                    if viz not in vistos:
                        vistos.add(viz)
                        nd = d - 1 if s == "tras" else d + 1
                        nos[viz] = nd
                        fila.append((viz, nd))
    else:
        cols = grafo["nos"][nid].get("colunas", [])
        real = coluna if coluna in cols else next((c for c in cols if c.lower() == coluna.lower()), None)
        if real is None:
            raise ErroLinhagem(f"{nid} não tem a coluna '{coluna}'. Colunas: {', '.join(cols[:80])}")
        for s in sentidos:
            fila, vistos = deque([(nid, real, 0, True, "direta")]), {(nid, real)}
            while fila:
                atual, c, d, exata, tipo = fila.popleft()
                for e in (idx["ct"] if s == "tras" else idx["cf"]).get((atual, c), []):
                    vn, vc = (e[0], e[1]) if s == "tras" else (e[2], e[3])
                    if (vn, vc) in vistos:
                        continue
                    vistos.add((vn, vc))
                    nd = d - 1 if s == "tras" else d + 1
                    ex = exata and e[5]
                    tp = "transformada" if (tipo == "transformada" or e[4] == "transformada") else "direta"
                    colunas.append({"no": vn, "coluna": vc, "distancia": nd, "tipo": tp, "exata": ex,
                                    "de": [e[0], e[1]], "para": [e[2], e[3]]})
                    nos.setdefault(vn, nd)
                    fila.append((vn, vc, nd, ex, tp))
        pares = {(c["de"][0], c["para"][0]) for c in colunas}
        arestas = [a for a in grafo["arestas"] if (a["de"], a["para"]) in pares]
        real_col = real
    vistos_a, uniq = set(), []
    for a in arestas:
        k = (a["de"], a["para"])
        if k not in vistos_a:
            vistos_a.add(k)
            uniq.append(a)
    detalhe = {k: {**grafo["nos"][k], "distancia": d} for k, d in nos.items()}
    return {"tabela": nid, "coluna": real_col if coluna else None, "direcao": direcao,
            "nivel": "coluna" if coluna else "tabela", "nos": detalhe, "arestas": uniq, "colunas": colunas}


def resumir(q: dict, limite_grupo: int = 4) -> dict:
    """Versão curta para o MCP: tabelas irmãs (mesmo grupo e mesma distância) viram uma linha com contagem."""
    if not q.get("tabela"):
        return q
    grupos = defaultdict(list)
    for k, n in q["nos"].items():
        grupos[(n["grupo"], n["distancia"])].append(k)
    nos = []
    for (g, d), membros in sorted(grupos.items(), key=lambda x: (x[0][1], x[0][0])):
        n0 = q["nos"][membros[0]]
        if len(membros) > limite_grupo:
            nos.append({"grupo": g, "distancia": d, "tipo": n0["tipo"], "quantas": len(membros), "exemplos": sorted(membros)[:3]})
        else:
            for m in sorted(membros):
                n = q["nos"][m]
                nos.append({k: n[k] for k in ("id", "tipo", "rotulo", "distancia", "url", "sistema", "aba") if k in n})
    membro_grupo = {m: g for (g, d), ms in grupos.items() if len(ms) > limite_grupo for m in ms}
    arestas = {}
    for a in q["arestas"]:
        de, para = membro_grupo.get(a["de"], a["de"]), membro_grupo.get(a["para"], a["para"])
        k = (de, para)
        if k not in arestas:
            arestas[k] = {"de": de, "para": para, "por": a["por"], "exata": a["exata"], "quantas": 0}
            if a.get("nota"):
                arestas[k]["nota"] = a["nota"]
        arestas[k]["quantas"] += 1
        arestas[k]["exata"] = arestas[k]["exata"] and a["exata"]
    out = {k: q[k] for k in ("tabela", "coluna", "direcao", "nivel")}
    out["nos"] = nos
    out["arestas"] = list(arestas.values())
    if q["nivel"] == "coluna":
        cols = {}
        for c in q["colunas"]:
            g = membro_grupo.get(c["no"], c["no"])
            k = (g, c["coluna"])
            if k not in cols:
                cols[k] = {"no": g, "coluna": c["coluna"], "distancia": c["distancia"], "tipo": c["tipo"], "exata": c["exata"], "quantas": 0}
            cols[k]["quantas"] += 1
            cols[k]["exata"] = cols[k]["exata"] and c["exata"]
            if c["tipo"] == "transformada":
                cols[k]["tipo"] = "transformada"
        out["colunas"] = sorted(cols.values(), key=lambda c: (c["distancia"], c["no"], c["coluna"]))
    return out
