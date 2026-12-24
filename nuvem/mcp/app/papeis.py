"""Governança de acesso do Meka DW: papéis, histórico e sincronização com a borda e o Airflow.

Fonte de verdade: governanca.papeis. Quatro papéis (desenho do Hugo, 24/12/2026):
  leitor   entra no site (página inicial, catálogo, painel), no Airflow como Viewer, e usa as leituras do MCP;
  gestao   o leitor mais cadastrar e rodar fontes do Claude-byte e propor modelos dbt (com validação, se a
           governanca.validacao mandar; padrão: exige, aprovada por admin ou elevado);
  elevado  equipe DataOps e cybersecurity: todas as ferramentas de leitura e de escrita, menos gerir papéis;
           Airflow como Admin;
  admin    poder total, inclusive conceder e revogar papéis e configurar a validação.
O atributo `validador` (validador_gestao) deixa uma pessoa aprovar propostas quando a config incluir
'validador_gestao' entre os aprovadores (decisão da Vanessa prevista para 28/12/2026).
Sincronização (idempotente, a cada mudança e a cada MCP_RECONCILIAR_S):
  - o arquivo da lista do oauth2-proxy (MCP_EMAILS_AUTORIZADOS), reescrito por troca atômica; o oauth2-proxy relê
    sozinho (observa o arquivo) e passa a recusar na hora quem saiu;
  - os papéis do Airflow nas tabelas do FAB (ab_user_role): admin = Admin, leitor = Viewer, sem papel = usuário
    desativado. Quem nunca entrou no Airflow ganha o papel no primeiro login (airflow/webserver_config.py lê a mesma
    tabela). O usuário local de serviço (sem @) não é tocado.
Regras: só admin concede ou revoga; e-mail só dos domínios da casa; motivo obrigatório; o sistema nunca fica sem admin.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import banco
import config

log = logging.getLogger("mcp.papeis")
PAPEIS = ("leitor", "gestao", "elevado", "admin")
PAPEL_AIRFLOW = {"admin": "Admin", "elevado": "Admin", "gestao": "Viewer", "leitor": "Viewer"}
EQUIPES = ("dataops", "ciberseguranca")
APROVADORES_VALIDOS = {"admin", "elevado", "gestao", "validador_gestao"}


TIPO_AGILIZA = "tipo de concessão de papel no Meka DW"  # nome oficial na kb/11 quando o tipo existir no Agiliza


def orientar_agiliza(papel_necessario: str, o_que: str) -> str:
    """Texto padrão de toda recusa por falta de papel (ajuste do Hugo, 24/12/2026 20:40)."""
    return (f"Sem permissão: {o_que} pede o papel {papel_necessario} no Meka DW. O caminho é abrir no Agiliza, setor "
            f"Cibersegurança, uma solicitação do {TIPO_AGILIZA}, dizendo o papel ({papel_necessario}) e o motivo. "
            "Agente: proponha abrir essa solicitação em nome da pessoa e só abra com o OK dela "
            "(procedimento pedir-autorizacao-no-agiliza do Meka Gateway).")


class Recusa(Exception):
    """Recusa de regra de negócio: vira isError com a mensagem, nunca traceback."""


def normalizar(email: str) -> str:
    e = (email or "").strip().lower()
    if e.count("@") != 1 or e.rsplit("@", 1)[1] not in config.DOMINIOS or not e.split("@")[0]:
        raise Recusa(f"E-mail inválido: use uma conta Google de {' ou '.join(sorted(config.DOMINIOS))}.")
    return e


def papel_de(email: str) -> str | None:
    with banco.dw() as c:
        r = c.execute("select papel from governanca.papeis where email = %s", ((email or "").lower(),)).fetchone()
    return r["papel"] if r else None


def pessoa(email: str) -> dict | None:
    with banco.dw() as c:
        return c.execute("select * from governanca.papeis where email = %s", ((email or "").lower(),)).fetchone()


def listar() -> list[dict]:
    with banco.dw() as c:
        return c.execute("""select email, papel, validador, equipes, concedido_por, concedido_em, motivo from governanca.papeis
                            order by array_position(array['admin','elevado','gestao','leitor'], papel), email""").fetchall()


def validacao() -> list[dict]:
    with banco.dw() as c:
        return c.execute("select * from governanca.validacao order by papel").fetchall()


def regra_validacao(papel: str) -> dict:
    with banco.dw() as c:
        r = c.execute("select * from governanca.validacao where papel = %s", (papel,)).fetchone()
    return r or {"papel": papel, "exige_validacao": True, "aprovadores": ["admin", "elevado"]}


def pode_aprovar(quem: str, papel_autor: str) -> bool:
    p = pessoa(quem)
    if not p:
        return False
    aprov = set(regra_validacao(papel_autor)["aprovadores"])
    return p["papel"] in aprov or (p["validador"] and "validador_gestao" in aprov)


def historico(email: str | None = None, limite: int = 50) -> list[dict]:
    with banco.dw() as c:
        if email:
            return c.execute("select * from governanca.historico_papeis where email = %s order by em desc limit %s",
                             (email.lower(), limite)).fetchall()
        return c.execute("select * from governanca.historico_papeis order by em desc limit %s", (limite,)).fetchall()


def _exigir_admin(por: str) -> None:
    if papel_de(por) != "admin":
        raise Recusa(orientar_agiliza("admin", "mudar papéis e a regra de validação"))


def _motivo(m: str) -> str:
    m = (m or "").strip()
    if len(m) < 5:
        raise Recusa("Informe o motivo (pelo menos 5 caracteres): ele fica no histórico de acesso.")
    return m[:500]


def vincular_agiliza(c, tipo: str, chave: str, numero: str | None, por: str) -> None:
    if numero:
        c.execute("insert into governanca.agiliza_vinculos (tipo, chave, numero, por) values (%s, %s, %s, %s) on conflict do nothing",
                  (tipo, chave, numero, por))


def agiliza_de(tipo: str, chaves: list[str]) -> dict[str, list[str]]:
    if not chaves:
        return {}
    with banco.dw() as c:
        rs = c.execute("select chave, array_agg(numero order by em) nums from governanca.agiliza_vinculos "
                       "where tipo = %s and chave = any(%s) group by chave", (tipo, list(chaves))).fetchall()
    return {r["chave"]: r["nums"] for r in rs}


def conceder(por: str, email: str, papel: str, motivo: str, agiliza_numero: str | None = None) -> dict:
    _exigir_admin(por)
    email, motivo = normalizar(email), _motivo(motivo)
    if papel not in PAPEIS:
        raise Recusa("Papel inválido: use leitor, gestao, elevado ou admin.")
    with banco.dw() as c:
        c.execute("lock table governanca.papeis in exclusive mode")
        antes = c.execute("select papel from governanca.papeis where email = %s", (email,)).fetchone()
        antes = antes["papel"] if antes else None
        if antes == papel:
            vincular_agiliza(c, "papel", email, agiliza_numero, por)
            return {"email": email, "papel": papel, "mudou": False, "nota": "a pessoa já tinha esse papel"}
        if antes == "admin" and papel != "admin":
            n = c.execute("select count(*) n from governanca.papeis where papel = 'admin'").fetchone()["n"]
            if n <= 1:
                raise Recusa("Esta é a última conta admin do Meka DW: conceda admin a outra pessoa antes de rebaixar esta.")
        c.execute("""insert into governanca.papeis (email, papel, concedido_por, motivo) values (%s, %s, %s, %s)
                     on conflict (email) do update set papel = excluded.papel, concedido_por = excluded.concedido_por,
                       concedido_em = now(), motivo = excluded.motivo""", (email, papel, por, motivo))
        c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, %s, %s, %s, %s)",
                  (email, antes, papel, por, motivo + (f" (Agiliza {agiliza_numero})" if agiliza_numero else "")))
        if papel not in ("elevado", "admin"):
            c.execute("update governanca.papeis set equipes = '{}' where email = %s", (email,))
        vincular_agiliza(c, "papel", email, agiliza_numero, por)
    sinc = sincronizar()
    return {"email": email, "antes": antes, "papel": papel, "mudou": True, "sincronizacao": sinc}


def revogar(por: str, email: str, motivo: str) -> dict:
    import oauth  # evita import circular
    _exigir_admin(por)
    email, motivo = normalizar(email), _motivo(motivo)
    with banco.dw() as c:
        c.execute("lock table governanca.papeis in exclusive mode")
        antes = c.execute("select papel from governanca.papeis where email = %s", (email,)).fetchone()
        if not antes:
            return {"email": email, "mudou": False, "nota": "a pessoa não tinha papel no Meka DW"}
        if antes["papel"] == "admin":
            n = c.execute("select count(*) n from governanca.papeis where papel = 'admin'").fetchone()["n"]
            if n <= 1:
                raise Recusa("Esta é a última conta admin do Meka DW: o sistema não pode ficar sem admin.")
        c.execute("delete from governanca.papeis where email = %s", (email,))
        c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, %s, null, %s, %s)",
                  (email, antes["papel"], por, motivo))
    tokens = oauth.revogar_tokens_de(email)
    sinc = sincronizar()
    return {"email": email, "antes": antes["papel"], "papel": None, "mudou": True, "conexoes_mcp_revogadas": tokens,
            "sincronizacao": sinc}


def configurar_validacao(por: str, papel: str, exige_validacao: bool, aprovadores: list[str], motivo: str) -> dict:
    _exigir_admin(por)
    motivo = _motivo(motivo)
    if papel not in ("gestao", "elevado", "admin"):
        raise Recusa("A validação se configura para gestao, elevado ou admin (leitor não propõe modelos).")
    aprov = sorted({a.strip() for a in aprovadores or [] if a.strip()})
    if not aprov or not set(aprov) <= APROVADORES_VALIDOS:
        raise Recusa("aprovadores: um ou mais de admin, elevado, gestao, validador_gestao.")
    with banco.dw() as c:
        antes = c.execute("select * from governanca.validacao where papel = %s", (papel,)).fetchone()
        c.execute("""insert into governanca.validacao (papel, exige_validacao, aprovadores, mudado_por, mudado_em)
                     values (%s, %s, %s, %s, now()) on conflict (papel) do update set exige_validacao = excluded.exige_validacao,
                     aprovadores = excluded.aprovadores, mudado_por = excluded.mudado_por, mudado_em = now()""",
                  (papel, bool(exige_validacao), aprov, por))
        txt = lambda r: f"validacao:{r['exige_validacao']}:{','.join(r['aprovadores'])}" if r else None  # noqa: E731
        c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, %s, %s, %s, %s)",
                  (f"[validacao {papel}]", txt(antes), txt({"exige_validacao": bool(exige_validacao), "aprovadores": aprov}), por, motivo))
    return {"papel": papel, "exige_validacao": bool(exige_validacao), "aprovadores": aprov}


def definir_equipes(por: str, email: str, equipes: list[str], motivo: str) -> dict:
    """Equipe é rótulo (dataops, ciberseguranca), espelhado nos grupos do Meka Gateway; o poder vem do papel."""
    _exigir_admin(por)
    email, motivo = normalizar(email), _motivo(motivo)
    eq = sorted({e.strip() for e in equipes or [] if e.strip()})
    if not set(eq) <= set(EQUIPES):
        raise Recusa("equipes: dataops e/ou ciberseguranca.")
    with banco.dw() as c:
        r = c.execute("select papel, equipes from governanca.papeis where email = %s", (email,)).fetchone()
        if not r:
            raise Recusa("A pessoa não tem papel no Meka DW: conceda um papel antes.")
        if eq and r["papel"] not in ("elevado", "admin"):
            raise Recusa("Equipe dataops ou ciberseguranca pede papel elevado ou admin.")
        c.execute("update governanca.papeis set equipes = %s where email = %s", (eq, email))
        c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, %s, %s, %s, %s)",
                  (email, "equipes:" + ",".join(r["equipes"]), "equipes:" + ",".join(eq), por, motivo))
    return {"email": email, "papel": r["papel"], "equipes": eq}


def marcar_validador(por: str, email: str, validador: bool, motivo: str) -> dict:
    _exigir_admin(por)
    email, motivo = normalizar(email), _motivo(motivo)
    with banco.dw() as c:
        r = c.execute("update governanca.papeis set validador = %s where email = %s returning papel", (bool(validador), email)).fetchone()
        if not r:
            raise Recusa("A pessoa não tem papel no Meka DW: conceda um papel antes.")
        c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, %s, %s, %s, %s)",
                  (email, f"validador:{not validador}", f"validador:{bool(validador)}", por, motivo))
    return {"email": email, "papel": r["papel"], "validador_gestao": bool(validador)}


# ---------------- semente e sincronização ----------------
def semear() -> int:
    """Só com a tabela vazia: carrega o acesso de hoje (semente-emails). Devolve quantos entraram."""
    p = Path(config.SEMENTE_EMAILS)
    with banco.dw() as c:
        if c.execute("select count(*) n from governanca.papeis").fetchone()["n"]:
            return 0
        if not p.exists():
            log.error("governanca.papeis vazia e sem semente em %s: ninguém tem acesso pelo MCP", p)
            return 0
        n = 0
        for linha in p.read_text(encoding="utf-8").splitlines():
            partes = linha.split()
            if not partes or partes[0].startswith("#") or len(partes) < 2 or partes[1] not in PAPEIS:
                continue
            eq = sorted({e for e in (partes[2].split(",") if len(partes) > 2 else []) if e in EQUIPES})
            c.execute("insert into governanca.papeis (email, papel, equipes, concedido_por, motivo) values (%s, %s, %s, 'semente', %s) "
                      "on conflict do nothing", (partes[0].lower(), partes[1], eq, "desenho de papéis do Hugo, 24/12/2026"))
            c.execute("insert into governanca.historico_papeis (email, antes, depois, por, motivo) values (%s, null, %s, 'semente', %s)",
                      (partes[0].lower(), partes[1], "desenho de papéis do Hugo, 24/12/2026"))
            n += 1
    return n


def _escrever_emails(emails: list[str]) -> bool:
    """Troca atômica; devolve True se o conteúdo mudou."""
    destino = Path(config.EMAILS_AUTORIZADOS)
    conteudo = "\n".join(sorted(set(emails))) + "\n"
    if destino.exists() and destino.read_text(encoding="utf-8") == conteudo:
        return False
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".emails-", dir=destino.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(conteudo)
    os.chmod(tmp, 0o644)
    os.replace(tmp, destino)
    return True


def _sincronizar_airflow(desejado: dict[str, str]) -> dict:
    mudancas = []
    with banco.airflow_meta() as c:
        roles = {r["name"]: r["id"] for r in c.execute("select id, name from ab_role").fetchall()}
        usuarios = c.execute("""select u.id, lower(u.username) username, u.active,
                                       coalesce(array_agg(r.name) filter (where r.name is not null), '{}') papeis
                                from ab_user u left join ab_user_role ur on ur.user_id = u.id
                                left join ab_role r on r.id = ur.role_id
                                where u.username like '%%@%%' group by u.id""").fetchall()
        for u in usuarios:
            papel = desejado.get(u["username"])
            if papel is None:
                if u["active"]:
                    c.execute("update ab_user set active = false where id = %s", (u["id"],))
                    mudancas.append(f"{u['username']}: desativado no Airflow")
                continue
            alvo = PAPEL_AIRFLOW[papel]
            if sorted(u["papeis"]) != [alvo]:
                c.execute("delete from ab_user_role where user_id = %s", (u["id"],))
                c.execute("insert into ab_user_role (id, user_id, role_id) values (nextval('ab_user_role_id_seq'), %s, %s)",
                          (u["id"], roles[alvo]))
                mudancas.append(f"{u['username']}: {','.join(u['papeis']) or 'sem papel'} -> {alvo}")
            if not u["active"]:
                c.execute("update ab_user set active = true where id = %s", (u["id"],))
                mudancas.append(f"{u['username']}: reativado no Airflow")
    return {"airflow": mudancas}


def sincronizar() -> dict:
    with banco.dw() as c:
        desejado = {r["email"]: r["papel"] for r in c.execute("select email, papel from governanca.papeis").fetchall()}
    if not desejado:  # nunca esvaziar a lista da borda por um banco vazio ou mal lido
        log.error("governanca.papeis vazia: sincronização suspensa")
        return {"erro": "governanca.papeis vazia; nada foi alterado"}
    out = {"lista_da_borda_mudou": _escrever_emails(list(desejado)), "pessoas_com_acesso": len(desejado)}
    try:
        out.update(_sincronizar_airflow(desejado))
    except Exception as e:
        log.exception("falha ao sincronizar papéis no Airflow")
        out["airflow_erro"] = type(e).__name__
    return out
