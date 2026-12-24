"""Camada de serviço do Claude-byte: o que a tela de cadastro e o MCP (Meka Gateway, sistema `dw`) chamam.

Ferramentas MCP correspondentes (padrão aprovado em 24/12/2026: `dw__claudebyte_<verbo>[_objeto]`):

    listar_presets()                                  -> dw__claudebyte_listar_presets
    listar_fontes(texto=None, tipo=None, ...)         -> dw__claudebyte_listar_fontes
    validar_fonte(proposta)                           -> dw__claudebyte_validar_fonte
    cadastrar_fonte(proposta, por, trazer_agora=True) -> dw__claudebyte_cadastrar_fonte
    desativar_fonte(nome, por, motivo=None)           -> dw__claudebyte_desativar_fonte
    reativar_fonte(nome, por)                         -> dw__claudebyte_reativar_fonte
    rodar_fonte(nome, por)                            -> dw__claudebyte_rodar_fonte
    ver_resultado(nome)                               -> dw__claudebyte_ver_resultado
    remover_fonte(nome, por, apagar_tabelas=False)    -> dw__claudebyte_remover_fonte
    ver_auditoria(limite=50, fonte=None)              -> dw__claudebyte_ver_auditoria

Entrada e saída sempre serializáveis em JSON. Toda escrita exige `por` (e-mail de quem faz) e grava uma
linha em claudebyte.auditoria. Quem pode escrever não é decidido aqui: a tela deixa quem passou pela
borda; o MCP confere o papel em governanca.papeis antes de chamar.

Uma proposta é {"preset": "<id de presets.yaml>", "campos": {...}}. A validação devolve a lista de
conferências, cada uma com nivel "ok", "aviso" ou "bloqueio"; só se cadastra sem bloqueio.

As fronteiras com o mundo de fora ficam em três objetos trocáveis nos testes: `google` (API do Sheets),
`banco` (consultas e auditoria no DW) e `executor` (a extração de verdade).
"""
from __future__ import annotations

import fcntl
import ipaddress
import json
import os
import re
import shutil
import socket
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from . import destino, rodar

PASTA = Path(__file__).resolve().parent.parent
SEGREDO_RE = re.compile(r"^CLAUDEBYTE_SEGREDO_[A-Z0-9_]+$")
SCHEMA_RE = re.compile(r"^(public|raw_[a-z0-9_]{1,50})$")
DATA_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$|^\d{5}$")
PASSOS_COMPARTILHAR = [
    "Abra a planilha e clique em Compartilhar (canto superior direito).",
    "Cole o e-mail da conta de serviço no campo de pessoas.",
    "Escolha Leitor (só leitura basta).",
    "Desmarque Notificar pessoas.",
    "Clique em Enviar (ou Compartilhar). A conferência volta a rodar sozinha.",
]


class ErroServico(Exception):
    """Erro de uso (fonte inexistente, proposta bloqueada). `codigo` vira o status HTTP na tela."""

    def __init__(self, mensagem: str, codigo: int = 400, detalhe: Any = None):
        super().__init__(mensagem)
        self.codigo = codigo
        self.detalhe = detalhe


# ---------------------------------------------------------------- fronteiras (trocadas nos testes)

class GoogleSheets:
    """A API do Google Sheets, com a conta de serviço do Claude-byte."""

    def conta_servico(self) -> str:
        caminho = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/opt/airflow/segredos/google-sa.json")
        try:
            return json.loads(Path(caminho).read_text())["client_email"]
        except Exception:
            return "(conta de serviço não encontrada)"

    def meta(self, spreadsheet_id: str) -> dict:
        """{"acesso": "ok"|"sem_acesso"|"nao_existe"|"erro", "titulo", "abas", "erro"}"""
        from googleapiclient.errors import HttpError

        from . import sheets

        try:
            m = sheets._com_retentativa(
                lambda: sheets.servico().spreadsheets()
                .get(spreadsheetId=spreadsheet_id, fields="properties.title,sheets.properties.title").execute(),
                tentativas=3,
            )
            return {"acesso": "ok", "titulo": m.get("properties", {}).get("title", ""),
                    "abas": [s["properties"]["title"] for s in m.get("sheets", [])]}
        except HttpError as e:
            st = getattr(e.resp, "status", 0)
            if st == 403:
                return {"acesso": "sem_acesso"}
            if st in (400, 404):
                return {"acesso": "nao_existe"}
            return {"acesso": "erro", "erro": f"Google respondeu {st}"}
        except Exception as e:  # rede
            return {"acesso": "erro", "erro": str(e)[:300]}

    def valores(self, spreadsheet_id: str, abas: list[str]) -> dict:
        from . import sheets

        return sheets.ler_abas(spreadsheet_id, abas)


class Banco:
    """O DW: o que as conferências consultam e a auditoria."""

    def _q(self, consulta: str, args: tuple = ()) -> list[tuple]:
        with destino.conectar() as conn, conn.cursor() as cur:
            cur.execute(consulta, args)
            return cur.fetchall() if cur.description else []

    def tabelas_existentes(self) -> set[str]:
        return {f"{s}.{t}" for s, t in self._q(
            "select schemaname, tablename from pg_tables where schemaname not in ('pg_catalog','information_schema')")}

    def mks_dos_cronogramas(self) -> dict[str, list[str]]:
        """MK (maiúsculo, sem espaço) -> tabelas BANCO de raw_cronogramas onde aparece."""
        tabs = [t for (t,) in self._q(
            """select c.table_name from information_schema.columns c
               where c.table_schema = 'raw_cronogramas' and c.column_name = 'MK'
                 and c.table_name like '%%\\_00\\_\\_\\_BANCO'""")]
        if not tabs:
            return {}
        partes = [f"""select upper(trim("MK")) as mk, '{t}' as t from raw_cronogramas."{t}" """
                  f"""where coalesce(trim("MK"),'') <> ''""" for t in tabs]
        out: dict[str, list[str]] = {}
        for mk, t in self._q(" union all ".join(partes)):
            out.setdefault(mk.replace(" ", ""), []).append(t)
        return out

    def auditar(self, por: str, acao: str, fonte: str, detalhe: dict, resultado: str) -> None:
        with destino.conectar() as conn, conn.cursor() as cur:
            cur.execute("create schema if not exists claudebyte")
            cur.execute("""create table if not exists claudebyte.auditoria (
                id bigserial primary key, quando timestamptz not null default now(), por text not null,
                acao text not null, fonte text, detalhe jsonb, resultado text)""")
            cur.execute("insert into claudebyte.auditoria (por, acao, fonte, detalhe, resultado) values (%s,%s,%s,%s,%s)",
                        (por, acao, fonte, json.dumps(detalhe, ensure_ascii=False, default=str), resultado))
            conn.commit()

    def auditoria(self, limite: int, fonte: str | None) -> list[dict]:
        try:
            linhas = self._q("""select quando, por, acao, fonte, detalhe, resultado from claudebyte.auditoria
                                where %s::text is null or fonte = %s order by id desc limit %s""", (fonte, fonte, limite))
        except Exception:
            return []
        return [{"quando": q.isoformat(), "por": p, "acao": a, "fonte": f, "detalhe": d, "resultado": r}
                for q, p, a, f, d, r in linhas]

    def execucoes(self, chaves: list[str], syncs: int = 5) -> list[dict]:
        try:
            linhas = self._q(
                """with ult as (select distinct sync_id from claudebyte.execucoes where fonte = any(%s)
                                order by sync_id desc limit %s)
                   select sync_id, tabela, linhas, status, erro, fim from claudebyte.execucoes
                   where fonte = any(%s) and sync_id in (select sync_id from ult) order by sync_id desc, tabela""",
                (chaves, syncs, chaves))
        except Exception:
            return []
        return [{"sync_id": s, "tabela": t, "linhas": n, "status": st, "erro": e, "fim": f.isoformat() if f else None}
                for s, t, n, st, e, f in linhas]

    def apagar_tabelas(self, tabelas: list[str]) -> None:
        from psycopg import sql
        with destino.conectar() as conn, conn.cursor() as cur:
            for st in tabelas:
                s, t = st.split(".", 1)
                cur.execute(sql.SQL("drop table if exists {}").format(sql.Identifier(s, t)))
            conn.commit()


class Executor:
    def rodar(self, fonte: dict, secao: str) -> dict:
        if secao == "sheets":
            return rodar.rodar_planilha(fonte)
        if secao == "fontes":
            return rodar.rodar_generica(fonte)
        if secao == "flowup":
            return {"fonte": "flowup", "tabelas": rodar.rodar_flowup(), "avisos": []}
        if secao == "odata":
            return {"fonte": fonte["nome"], "tabelas": rodar.rodar_odata(), "avisos": ["roda todas as entidades OData"]}
        raise ErroServico(f"não sei rodar a seção {secao}")

    def amostra(self, fonte: dict) -> list[dict]:
        from . import genericos
        return [{"tabela": l.tabela, "colunas": l.colunas, "linhas": len(l.linhas)} for l in genericos.lotes(fonte, limite=20)]


google = GoogleSheets()
banco = Banco()
executor = Executor()


# ---------------------------------------------------------------- configuração

def _config_path() -> Path:
    return Path(os.environ.get("CLAUDEBYTE_CONFIG", str(rodar.CONFIG)))


def _presets_path() -> Path:
    return Path(os.environ.get("CLAUDEBYTE_PRESETS", str(PASTA / "presets.yaml")))


def _presets() -> dict:
    return yaml.safe_load(_presets_path().read_text(encoding="utf-8"))["presets"]


def _config() -> dict:
    p = _config_path()
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _todas(cfg: dict) -> list[tuple[str, dict]]:
    """(seção, entrada) de todas as fontes, inclusive as fixas (flowup e odata)."""
    out = [("sheets", f) for f in cfg.get("sheets") or []]
    out += [("fontes", f) for f in cfg.get("fontes") or []]
    if cfg.get("flowup"):
        out.append(("flowup", {"nome": "flowup", "tipo": "mysql", **cfg["flowup"]}))
    out += [("odata", {"tipo": "odata", **f}) for f in cfg.get("odata") or []]
    return out


def _tipo(secao: str, f: dict) -> str:
    return "sheets" if secao == "sheets" else f.get("tipo", secao)


def _tabelas(secao: str, f: dict) -> list[str]:
    s = f.get("schema", "")
    if secao == "sheets":
        out = []
        for a in f.get("abas", []):
            nome_aba = a if isinstance(a, str) else a["aba"]
            t = (a.get("tabela") if isinstance(a, dict) else None) or destino.nome_airbyte(f.get("prefixo", "") + nome_aba)
            out.append(f"{s}.{t}")
        return out
    if f.get("tipo") == "mysql" or secao == "flowup":
        return [f"{s}.{f.get('prefixo', '')}{t.lower()}" for t in f.get("tabelas", [])]
    return [f"{s}.{f['tabela']}"] if f.get("tabela") else []


def _achar(nome: str, cfg: dict | None = None) -> tuple[str, dict]:
    for secao, f in _todas(cfg or _config()):
        if f.get("nome") == nome:
            return secao, f
    raise ErroServico(f"fonte '{nome}' não existe", 404)


def _resumo(secao: str, f: dict) -> dict:
    return {"nome": f["nome"], "secao": secao, "tipo": _tipo(secao, f), "preset": f.get("preset"),
            "schema": f.get("schema"), "ativo": f.get("ativo", True), "tabelas": _tabelas(secao, f),
            "spreadsheet_id": f.get("spreadsheet_id"), "cadastrado_por": f.get("cadastrado_por"),
            "cadastrado_em": f.get("cadastrado_em"), "editavel": secao in ("sheets", "fontes")}


# ---------------------------------------------------------------- leitura

def listar_presets() -> dict:
    out = []
    for pid, p in _presets().items():
        out.append({"id": pid, "titulo": p["titulo"], "descricao": p.get("descricao", "").strip(), "tipo": p["tipo"],
                    "campos": p.get("campos", []), "derivado": p.get("derivado", {}), "abas": p.get("abas"),
                    "conferencias": p.get("conferencias", []), "depois": (p.get("depois") or "").strip()})
    return {"presets": out, "conta_servico": google.conta_servico()}


def listar_fontes(texto: str | None = None, tipo: str | None = None, somente_ativas: bool = False,
                  limite: int = 500) -> dict:
    t = (texto or "").lower().strip()
    out = []
    for secao, f in _todas(_config()):
        r = _resumo(secao, f)
        if tipo and r["tipo"] != tipo and r.get("preset") != tipo:
            continue
        if somente_ativas and not r["ativo"]:
            continue
        if t and t not in json.dumps(r, ensure_ascii=False).lower():
            continue
        out.append(r)
    return {"total": len(out), "fontes": out[:limite]}


def ver_resultado(nome: str) -> dict:
    secao, f = _achar(nome)
    tipo = _tipo(secao, f)
    chaves = {"sheets": [f"sheets:{nome}"], "flowup": ["flowup"], "odata": [f"odata:{nome}"]}.get(secao, [f"{tipo}:{nome}"])
    ex = banco.execucoes(chaves)
    ultimo = [e for e in ex if ex and e["sync_id"] == ex[0]["sync_id"]]
    return {"fonte": _resumo(secao, f), "ultimo": ultimo,
            "status": None if not ultimo else ("ok" if all(e["status"] == "ok" for e in ultimo) else "falha"),
            "historico": ex}


def ver_auditoria(limite: int = 50, fonte: str | None = None) -> dict:
    return {"auditoria": banco.auditoria(max(1, min(int(limite), 500)), fonte)}


# ---------------------------------------------------------------- normalização dos campos

def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _slug(t: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]", "_", _sem_acento(t).lower())).strip("_")


def _url_publica(v: str) -> str:
    u = urlparse(v.strip())
    if u.scheme != "https" or not u.hostname:
        raise ValueError("use uma URL https://")
    try:
        ips = {ai[4][0] for ai in socket.getaddrinfo(u.hostname, None)}
    except socket.gaierror:
        raise ValueError(f"o endereço {u.hostname} não resolve")
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast:
            raise ValueError("a URL aponta para a rede interna; só endereço público")
    return v.strip()


def _normalizar(regra: str | None, v: Any) -> Any:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if regra is None:
        return v.strip() if isinstance(v, str) else v
    s = str(v).strip()
    if regra == "codigo_mk":
        d = re.sub(r"(?i)^mk[\s_-]*", "", s)
        if not re.fullmatch(r"\d{3,4}", d):
            raise ValueError("o código é MK seguido de 3 ou 4 dígitos, por exemplo MK930")
        return d
    if regra == "spreadsheet_id":
        m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})", s)
        if m:
            return m.group(1)
        if re.fullmatch(r"[A-Za-z0-9_-]{30,}", s):
            return s
        raise ValueError("cole o link da planilha do Google (docs.google.com/spreadsheets/d/...)")
    if regra == "slug_pessoa":
        r = _slug(s)
        if len(r) < 3 or "_" not in r:
            raise ValueError("escreva nome e sobrenome, por exemplo Maria Souza")
        return r
    if regra == "slug":
        r = _slug(s)
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", r):
            raise ValueError("use letras, números e _, começando por letra")
        return r
    if regra == "schema":
        r = s.lower()
        if not SCHEMA_RE.fullmatch(r):
            raise ValueError("o destino é public ou um schema raw_* (raw_algo); camadas stg, int e mart são do dbt")
        return r
    if regra == "prefixo":
        r = _slug(s)
        return (r + "_") if r and not r.endswith("_") else r
    if regra == "tabela":
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", s):
            raise ValueError("nome de tabela com letras, números e _, até 63 caracteres")
        return s
    if regra == "env":
        r = s.upper()
        if not SEGREDO_RE.fullmatch(r):
            raise ValueError("segredo só por variável CLAUDEBYTE_SEGREDO_<NOME>, posta no .env da VM por um administrador")
        return r
    if regra == "url_publica":
        return _url_publica(s)
    raise ValueError(f"regra de normalização desconhecida: {regra}")


# ---------------------------------------------------------------- validação

def _chk(lista: list, cid: str, nivel: str, titulo: str, mensagem: str = "", **extra) -> None:
    lista.append({"id": cid, "nivel": nivel, "titulo": titulo, "mensagem": mensagem, **extra})


def _norm_aba(t: str) -> str:
    return re.sub(r"\s+", "", _sem_acento(t).casefold())


def _letra(i: int) -> str:
    out, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _montar(preset_id: str, preset: dict, campos: dict, chks: list) -> dict | None:
    valores: dict[str, Any] = {}
    erro = False
    for c in preset.get("campos", []):
        bruto = (campos or {}).get(c["id"], c.get("padrao"))
        try:
            if c.get("tipo") in ("lista", "lista_abas"):
                if isinstance(bruto, str):
                    bruto = [x.strip() for x in bruto.split(",")]
                v = [x for x in (bruto or []) if str(x).strip()] or None
            elif c.get("tipo") == "inteiro":
                v = int(bruto) if bruto not in (None, "") else None
                if v is not None and not 1 <= v <= 24:
                    raise ValueError("entre 1 e 24")
            else:
                v = _normalizar(c.get("normalizar"), bruto)
        except (ValueError, TypeError) as e:
            _chk(chks, f"campo:{c['id']}", "bloqueio", c["rotulo"], str(e))
            erro = True
            continue
        if v is None and c.get("obrigatorio"):
            _chk(chks, f"campo:{c['id']}", "bloqueio", c["rotulo"], "campo obrigatório")
            erro = True
        valores[c["id"]] = v
    if erro:
        return None
    der = {k: str(v).format(**valores) for k, v in (preset.get("derivado") or {}).items()}
    f: dict[str, Any] = {"nome": der.get("nome") or valores.get("nome"), "preset": preset_id}
    if preset["secao"] == "sheets":
        f["spreadsheet_id"] = valores["planilha"]
        f["schema"] = der.get("schema") or valores.get("schema")
        f["prefixo"] = (der.get("prefixo") if "prefixo" in der else valores.get("prefixo")) or ""
        f["prefixo"] = f["prefixo"].lower()
        f["abas"] = list(preset.get("abas") or valores.get("abas") or [])
    else:
        f["tipo"] = preset["tipo"]
        for k, v in valores.items():
            if k != "nome" and v is not None:
                f[k] = v
        f.setdefault("prefixo", "") if preset["tipo"] == "mysql" else None
    f["ativo"] = True
    return f


def validar_fonte(proposta: dict) -> dict:
    """Confere a proposta sem gravar nada. Devolve {ok, fonte, checagens, acesso, planilha, tabelas, depois}."""
    chks: list[dict] = []
    presets = _presets()
    pid = (proposta or {}).get("preset")
    if pid not in presets:
        raise ErroServico(f"preset '{pid}' não existe; use um de: {', '.join(presets)}")
    preset = presets[pid]
    fonte = _montar(pid, preset, (proposta or {}).get("campos") or {}, chks)
    resp: dict[str, Any] = {"ok": False, "preset": pid, "fonte": fonte, "checagens": chks, "acesso": None,
                            "planilha": None, "tabelas": [], "depois": (preset.get("depois") or "").strip()}
    if fonte is None:
        return resp
    confs = preset.get("conferencias", [])
    cfg = _config()
    todas = _todas(cfg)
    dados: dict = {}

    if "nome_livre" in confs:
        existente = next(((s, f) for s, f in todas if f.get("nome") == fonte["nome"]), None)
        if existente:
            s, f = existente
            msg = (f"a fonte '{fonte['nome']}' já está cadastrada" +
                   ("" if f.get("ativo", True) else " e desativada: reative em vez de cadastrar de novo"))
            _chk(chks, "nome_livre", "bloqueio", "Código ou nome já cadastrado", msg, fonte_existente=f["nome"])
        else:
            _chk(chks, "nome_livre", "ok", "Nome livre", f"a fonte vai se chamar {fonte['nome']}")

    if preset["secao"] == "sheets":
        sid = fonte["spreadsheet_id"]
        url = f"https://docs.google.com/spreadsheets/d/{sid}/edit"
        if "planilha_livre" in confs:
            dono = next((f["nome"] for s, f in todas if s == "sheets" and f.get("spreadsheet_id") == sid
                         and f.get("nome") != fonte["nome"]), None)
            if dono:
                _chk(chks, "planilha_livre", "bloqueio", "Planilha já cadastrada",
                     f"esta planilha já é lida pela fonte '{dono}'. Uma planilha entra uma vez só (um MK em duas fontes derruba o Power BI).",
                     fonte_existente=dono)
            else:
                _chk(chks, "planilha_livre", "ok", "Planilha ainda não cadastrada")
        meta = google.meta(sid)
        resp["acesso"] = {"tem_acesso": meta["acesso"] == "ok", "conta_servico": google.conta_servico(),
                          "url_planilha": url, "passos": PASSOS_COMPARTILHAR}
        if meta["acesso"] == "sem_acesso":
            _chk(chks, "acesso", "bloqueio", "O Claude-byte ainda não lê esta planilha",
                 "compartilhe a planilha com a conta de serviço, como Leitor")
            return resp
        if meta["acesso"] == "nao_existe":
            _chk(chks, "acesso", "bloqueio", "Planilha não encontrada", "confira o link: o Google não achou esta planilha")
            return resp
        if meta["acesso"] != "ok":
            _chk(chks, "acesso", "bloqueio", "Não deu para falar com o Google", meta.get("erro", ""))
            return resp
        _chk(chks, "acesso", "ok", "O Claude-byte lê a planilha", f"“{meta['titulo']}”")
        resp["planilha"] = {"titulo": meta["titulo"], "abas": meta["abas"]}

        if not fonte["abas"]:
            _chk(chks, "abas", "bloqueio", "Escolha as abas", "marque ao menos uma aba da planilha para trazer",
                 disponiveis=meta["abas"])
        elif "abas" in confs:
            existentes = meta["abas"]
            faltou = False
            for aba in fonte["abas"]:
                if aba in existentes:
                    continue
                faltou = True
                parecida = next((e for e in existentes if _norm_aba(e) == _norm_aba(aba)), None)
                if parecida:
                    _chk(chks, f"aba:{aba}", "bloqueio", f"Aba “{parecida}” com nome diferente",
                         f"renomeie na planilha “{parecida}” para “{aba}”, exatamente assim", aba=aba, encontrada=parecida)
                else:
                    _chk(chks, f"aba:{aba}", "bloqueio", f"Falta a aba “{aba}”",
                         ("o modelo pede essa aba; confira se a planilha é a certa" if preset.get("abas")
                          else "essa aba não existe na planilha"), aba=aba, disponiveis=existentes)
            if not faltou:
                _chk(chks, "abas", "ok", "Abas conferidas", ", ".join(fonte["abas"]))
        lidas = [a for a in fonte["abas"] if a in meta["abas"]]
        if lidas and any(c in confs for c in ("mk_duplicado", "colunas_padrao", "datas")):
            dados = google.valores(sid, lidas)

        if "titulo_codigo" in confs and pid == "cronograma":
            nums = set(re.findall(r"(?i)mk\s*0*(\d{3,4})", meta["titulo"]))
            if nums and fonte["nome"][2:] not in nums:
                _chk(chks, "titulo_codigo", "aviso", "O título cita outro código",
                     f"a planilha se chama “{meta['titulo']}”, e o código informado é MK{fonte['nome'][2:]}. Confira.")

        if "mk_duplicado" in confs and "00 - BANCO" in dados:
            cab, linhas = dados["00 - BANCO"]
            if "MK" not in cab:
                _chk(chks, "mk_duplicado", "bloqueio", "A aba 00 - BANCO não tem a coluna MK",
                     "o cabeçalho (linha 1) precisa de uma coluna chamada MK")
            else:
                i = cab.index("MK")
                vistos: dict[str, list[int]] = {}
                for n, ln in enumerate(linhas, start=2):
                    v = str(ln[i]).strip().upper().replace(" ", "") if i < len(ln) and str(ln[i]).strip() else ""
                    if v:
                        vistos.setdefault(v, []).append(n)
                internos = {k: v for k, v in vistos.items() if len(v) > 1}
                proprio = f"{fonte['prefixo']}00___BANCO"
                outros = {}
                if vistos:
                    mapa = banco.mks_dos_cronogramas()
                    for mk in vistos:
                        tabs = [t for t in mapa.get(mk, []) if t != proprio]
                        if tabs:
                            outros[mk] = sorted({t.split("_00___")[0] for t in tabs})
                if not vistos:
                    _chk(chks, "mk_duplicado", "aviso", "Nenhum MK na aba 00 - BANCO",
                         "a coluna MK está vazia; o projeto não vai aparecer no Power BI até ter o código")
                elif internos or outros:
                    partes = [f"{k} nas linhas {', '.join(map(str, v))}" for k, v in internos.items()]
                    partes += [f"{k} já está no cronograma {', '.join(v)}" for k, v in outros.items()]
                    _chk(chks, "mk_duplicado", "bloqueio", "MK duplicado",
                         "um MK só pode existir numa planilha, senão o refresh do Power BI inteiro cai: " + "; ".join(partes),
                         repetidos_na_planilha=internos, em_outros_cronogramas=outros)
                else:
                    _chk(chks, "mk_duplicado", "ok", "MK sem duplicata", ", ".join(sorted(vistos)))

        if "colunas_padrao" in confs and dados:
            for aba, padrao in (preset.get("colunas_padrao") or {}).items():
                if aba not in dados:
                    continue
                tem = {destino.nome_airbyte(h) for h in dados[aba][0]}
                falta = [p.replace("\n", " ").strip() for p in padrao if destino.nome_airbyte(p) not in tem]
                if falta:
                    _chk(chks, f"colunas:{aba}", "aviso", f"Colunas fora do padrão em “{aba}”",
                         "não achei: " + ", ".join(falta) + ". Se a planilha é de um modelo antigo, o relatório pode sair incompleto.",
                         faltando=falta)
            if not any(c["id"].startswith("colunas:") for c in chks):
                _chk(chks, "colunas_padrao", "ok", "Colunas no padrão")

        if "datas" in confs and dados:
            achados = []
            for aba, (cab, linhas) in dados.items():
                for j, h in enumerate(cab):
                    if not str(h).strip():
                        continue
                    vals = [(n, str(ln[j]).strip()) for n, ln in enumerate(linhas, start=2) if j < len(ln) and str(ln[j]).strip()]
                    if len(vals) < 5:
                        continue
                    ruins = [(n, v) for n, v in vals if not DATA_RE.match(v)]
                    if ruins and (len(vals) - len(ruins)) / len(vals) >= 0.8:
                        achados.append({"aba": aba, "coluna": str(h).replace("\n", " ").strip(),
                                        "celulas": [f"{_letra(j)}{n}" for n, _ in ruins[:10]],
                                        "valores": [v for _, v in ruins[:10]]})
            if achados:
                txt = "; ".join(f"{a['aba']} › {a['coluna']}: {', '.join(f'{c} ({v})' for c, v in zip(a['celulas'], a['valores']))}"
                                for a in achados)
                _chk(chks, "datas", "aviso", "Datas fora de DD/MM/AAAA",
                     "uma célula assim transforma a coluna inteira em texto e o Power BI para de ler a data. Corrija na planilha: " + txt,
                     achados=achados)
            else:
                _chk(chks, "datas", "ok", "Datas no padrão")

    if preset["secao"] == "fontes":
        if "segredo" in confs:
            faltam = [fonte[k] for k in ("url_env", "token_env", "usuario_env", "senha_env")
                      if fonte.get(k) and not os.environ.get(fonte[k])]
            if faltam:
                _chk(chks, "segredo", "bloqueio", "Segredo ainda não está na VM",
                     f"peça a um administrador do Meka DW para pôr {', '.join(faltam)} no .env da tauren "
                     "(segredos/claudebyte-fontes.env) e reiniciar o Claude-byte. O valor nunca passa por esta tela.")
            else:
                _chk(chks, "segredo", "ok", "Segredos presentes na VM")
        if "conexao" in confs and not any(c["nivel"] == "bloqueio" for c in chks):
            try:
                am = executor.amostra(fonte)
                _chk(chks, "conexao", "ok", "Conexão testada",
                     "; ".join(f"{a['tabela']}: {len(a['colunas'])} colunas" for a in am), amostra=am)
            except Exception as e:
                _chk(chks, "conexao", "bloqueio", "Não consegui ler a fonte", str(e)[:400])

    resp["tabelas"] = _tabelas(preset["secao"], fonte)
    if "tabelas_livres" in confs or preset["secao"] == "sheets":
        donos = {t: f["nome"] for s, f in todas for t in _tabelas(s, f)}
        tomadas = {t: donos[t] for t in resp["tabelas"] if t in donos}
        if tomadas:
            _chk(chks, "tabelas_livres", "bloqueio", "Tabela de destino já é de outra fonte",
                 "; ".join(f"{t} é gravada por '{d}'" for t, d in tomadas.items()))
        else:
            existem = sorted(set(resp["tabelas"]) & banco.tabelas_existentes())
            if existem:
                _chk(chks, "tabelas_livres", "aviso", "Tabela já existe no DW",
                     f"{', '.join(existem)} existe sem fonte cadastrada e vai ser sobrescrita pela extração")
            else:
                _chk(chks, "tabelas_livres", "ok", "Tabelas de destino livres", ", ".join(resp["tabelas"]))

    resp["ok"] = not any(c["nivel"] == "bloqueio" for c in chks)
    return resp


# ---------------------------------------------------------------- escrita no fontes.yaml

def _agora() -> str:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/Recife")).isoformat(timespec="seconds")


class _Trava:
    def __enter__(self):
        p = _config_path()
        self.f = open(p.parent / ".fontes.lock", "a+")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _gravar_texto(novo: str, acao: str) -> None:
    p = _config_path()
    bk = p.parent / ".backups"
    if not bk.exists():
        bk.mkdir()
        try:
            os.chown(bk, -1, p.parent.stat().st_gid)
            os.chmod(bk, 0o2775)
        except OSError:
            pass
    if p.exists():
        shutil.copy2(p, bk / f"{p.name}.{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.{acao}")
        antigos = sorted(bk.glob(f"{p.name}.*"))
        for velho in antigos[:-100]:
            velho.unlink(missing_ok=True)
    tmp = p.parent / f".{p.name}.tmp"
    tmp.write_text(novo, encoding="utf-8")
    os.chmod(tmp, 0o664)
    try:  # mantém o grupo da pasta (ubuntu na tauren), para quem faz deploy continuar podendo escrever
        os.chown(tmp, -1, p.parent.stat().st_gid)
    except OSError:
        pass
    os.replace(tmp, p)


def _limites_secao(linhas: list[str], secao: str) -> tuple[int, int] | None:
    ini = next((i for i, l in enumerate(linhas) if re.match(rf"^{secao}:\s*$", l)), None)
    if ini is None:
        return None
    fim = next((j for j in range(ini + 1, len(linhas)) if re.match(r"^[A-Za-z_][\w-]*:", linhas[j])), len(linhas))
    return ini, fim


def _limites_entrada(linhas: list[str], secao: str, nome: str) -> tuple[int, int]:
    lim = _limites_secao(linhas, secao)
    if not lim:
        raise ErroServico(f"seção {secao} não existe no fontes.yaml", 500)
    ini, fim = lim
    for i in range(ini + 1, fim):
        m = re.match(r"^- nome:\s*['\"]?([^'\"]+?)['\"]?\s*$", linhas[i])
        if m and m.group(1) == nome:
            j = next((k for k in range(i + 1, fim) if linhas[k].startswith("- ")), fim)
            return i, j
    raise ErroServico(f"não achei a entrada '{nome}' na seção {secao}", 500)


def _conferir_mudanca(antes: dict, novo_txt: str, esperado: dict) -> None:
    depois = yaml.safe_load(novo_txt)
    if depois != esperado:
        raise ErroServico("a edição do fontes.yaml não deu o resultado esperado; nada foi gravado", 500)


def _dump_entrada(f: dict) -> str:
    return yaml.safe_dump([f], allow_unicode=True, sort_keys=False, default_flow_style=False, width=4096)


def cadastrar_fonte(proposta: dict, por: str, trazer_agora: bool = True) -> dict:
    """Valida de novo, grava a entrada no fontes.yaml (com trava e backup) e, por padrão, extrai na hora."""
    if not por:
        raise ErroServico("falta o e-mail de quem cadastra (por)", 401)
    val = validar_fonte(proposta)
    if not val["ok"]:
        banco.auditar(por, "cadastrar", (val.get("fonte") or {}).get("nome"), {"proposta": proposta,
                      "bloqueios": [c for c in val["checagens"] if c["nivel"] == "bloqueio"]}, "bloqueado")
        raise ErroServico("a proposta tem bloqueio; corrija e confira de novo", 409, val)
    secao = _presets()[val["preset"]]["secao"]
    fonte = dict(val["fonte"], cadastrado_por=por, cadastrado_em=_agora())
    with _Trava():
        p = _config_path()
        txt = p.read_text(encoding="utf-8") if p.exists() else ""
        antes = yaml.safe_load(txt) or {}
        if any(f.get("nome") == fonte["nome"] for _, f in _todas(antes)):
            raise ErroServico(f"'{fonte['nome']}' acabou de ser cadastrada por outra pessoa", 409)
        linhas = txt.splitlines(keepends=True)
        if linhas and not linhas[-1].endswith("\n"):
            linhas[-1] += "\n"
        lim = _limites_secao(linhas, secao)
        bloco = _dump_entrada(fonte)
        if lim is None:
            novo = "".join(linhas) + f"{secao}:\n" + bloco
        else:
            fim = lim[1]
            while fim > lim[0] + 1 and not linhas[fim - 1].strip():  # insere antes das linhas em branco do fim
                fim -= 1
            novo = "".join(linhas[:fim]) + bloco + "".join(linhas[fim:])
        esperado = json.loads(json.dumps(antes))
        esperado.setdefault(secao, [])
        if esperado[secao] is None:
            esperado[secao] = []
        esperado[secao].append(json.loads(json.dumps(fonte)))
        _conferir_mudanca(antes, novo, esperado)
        _gravar_texto(novo, "cadastrar")
    resultado = None
    if trazer_agora:
        try:
            resultado = executor.rodar(fonte, secao)
        except Exception as e:
            resultado = {"erro": str(e)[:500]}
    banco.auditar(por, "cadastrar", fonte["nome"], {"fonte": fonte, "extracao": resultado}, "ok")
    return {"ok": True, "fonte": _resumo(secao, fonte), "extracao": resultado, "checagens": val["checagens"],
            "depois": val["depois"]}


def _mudar_ativo(nome: str, por: str, ativo: bool, motivo: str | None) -> dict:
    if not por:
        raise ErroServico("falta o e-mail de quem faz (por)", 401)
    acao = "reativar" if ativo else "desativar"
    with _Trava():
        p = _config_path()
        txt = p.read_text(encoding="utf-8")
        antes = yaml.safe_load(txt)
        secao, f = _achar(nome, antes)
        if secao not in ("sheets", "fontes"):
            raise ErroServico(f"'{nome}' é fonte fixa ({secao}); muda pelo repositório, não por aqui", 400)
        if f.get("ativo", True) == ativo:
            return {"ok": True, "mudou": False, "fonte": _resumo(secao, f)}
        linhas = txt.splitlines(keepends=True)
        i, j = _limites_entrada(linhas, secao, nome)
        k = next((x for x in range(i, j) if re.match(r"^  ativo:\s*(true|false)\s*$", linhas[x])), None)
        if k is not None:
            linhas[k] = f"  ativo: {'true' if ativo else 'false'}\n"
        else:
            linhas.insert(i + 1, f"  ativo: {'true' if ativo else 'false'}\n")
        novo = "".join(linhas)
        esperado = json.loads(json.dumps(antes))
        for e in esperado[secao]:
            if e.get("nome") == nome:
                e["ativo"] = ativo
        _conferir_mudanca(antes, novo, esperado)
        _gravar_texto(novo, acao)
    f = dict(f, ativo=ativo)
    banco.auditar(por, acao, nome, {"motivo": motivo}, "ok")
    return {"ok": True, "mudou": True, "fonte": _resumo(secao, f)}


def desativar_fonte(nome: str, por: str, motivo: str | None = None) -> dict:
    """Para de extrair (a entrada fica no fontes.yaml com ativo: false; as tabelas ficam como estão)."""
    return _mudar_ativo(nome, por, False, motivo)


def reativar_fonte(nome: str, por: str) -> dict:
    return _mudar_ativo(nome, por, True, None)


def remover_fonte(nome: str, por: str, apagar_tabelas: bool = False) -> dict:
    """Tira a entrada do fontes.yaml. Só para fonte cadastrada pela tela ou pelo MCP (tem cadastrado_por);
    as que vieram do Airbyte se desativam, não se removem. apagar_tabelas=True também dropa as tabelas."""
    if not por:
        raise ErroServico("falta o e-mail de quem faz (por)", 401)
    with _Trava():
        p = _config_path()
        txt = p.read_text(encoding="utf-8")
        antes = yaml.safe_load(txt)
        secao, f = _achar(nome, antes)
        if secao not in ("sheets", "fontes") or not f.get("cadastrado_por"):
            raise ErroServico(f"'{nome}' não foi cadastrada pela tela nem pelo MCP; desative em vez de remover", 400)
        linhas = txt.splitlines(keepends=True)
        i, j = _limites_entrada(linhas, secao, nome)
        novo = "".join(linhas[:i] + linhas[j:])
        esperado = json.loads(json.dumps(antes))
        esperado[secao] = [e for e in esperado[secao] if e.get("nome") != nome]
        _conferir_mudanca(antes, novo, esperado)
        _gravar_texto(novo, "remover")
    tabelas = _tabelas(secao, f)
    if apagar_tabelas:
        banco.apagar_tabelas(tabelas)
    banco.auditar(por, "remover", nome, {"fonte": f, "apagar_tabelas": apagar_tabelas, "tabelas": tabelas}, "ok")
    return {"ok": True, "removida": nome, "tabelas_apagadas": tabelas if apagar_tabelas else []}


def rodar_fonte(nome: str, por: str) -> dict:
    """Extrai a fonte agora, fora do agendamento. O dbt pega no próximo pipeline_transformacao (:30)."""
    if not por:
        raise ErroServico("falta o e-mail de quem faz (por)", 401)
    secao, f = _achar(nome)
    if not f.get("ativo", True):
        raise ErroServico(f"'{nome}' está desativada; reative antes de rodar", 409)
    try:
        r = executor.rodar(f, secao)
        banco.auditar(por, "rodar", nome, {"extracao": r}, "ok")
        return {"ok": True, "extracao": r}
    except ErroServico:
        raise
    except Exception as e:
        banco.auditar(por, "rodar", nome, {"erro": str(e)[:1000]}, "falha")
        raise ErroServico(f"a extração falhou: {str(e)[:400]}", 502)
