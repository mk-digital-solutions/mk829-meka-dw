"""Painel de saúde do Meka DW (observabilidade mínima), gerado a cada 5 minutos.

Lê, só leitura: o DW (tamanho, tabelas por camada, últimas extrações do Claude-byte), o banco de
metadados do Airflow (última execução de cada DAG, falhas em 24 h, erros de import) e a máquina
(memória, carga, disco, validade do certificado). Grava status.json e index.html em PAINEL_SAIDA.
Sem dependência além de psycopg e PyYAML, que a imagem do Airflow já tem.
"""
from __future__ import annotations

import html
import json
import os
import shutil
import ssl
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

TZ = ZoneInfo("America/Recife")
SAIDA = Path(os.environ.get("PAINEL_SAIDA", "/srv/painel"))
INTERVALO = int(os.environ.get("PAINEL_INTERVALO", "300"))


def _dsn_airflow() -> str:
    s = os.environ["AIRFLOW__DATABASE__SQL_ALCHEMY_CONN"]
    return s.replace("postgresql+psycopg2://", "postgresql://")


def dw() -> dict:
    out: dict = {"ok": False}
    with psycopg.connect(os.environ["DW_PG_DSN"], connect_timeout=5) as c, c.cursor() as cur:
        cur.execute("select pg_database_size(current_database()), version()")
        tam, ver = cur.fetchone()
        cur.execute(
            """select split_part(table_schema,'_',1) as camada, count(distinct table_schema), count(*)
               from information_schema.tables where table_type='BASE TABLE'
                 and table_schema !~ '^(pg_|information_schema|claudebyte)'
               group by 1 order by 1"""
        )
        camadas = [{"camada": a, "schemas": b, "tabelas": n} for a, b, n in cur.fetchall()]
        extr = []
        cur.execute("select to_regclass('claudebyte.execucoes') is not null")
        if cur.fetchone()[0]:
            cur.execute(
                """select fonte, max(fim) filter (where status='ok'),
                          (array_agg(status order by fim desc))[1], (array_agg(erro order by fim desc))[1],
                          count(distinct tabela) filter (where fim > now() - interval '1 day'),
                          sum(linhas) filter (where fim > now() - interval '2 hours' and status='ok')
                   from claudebyte.execucoes group by 1 order by 1"""
            )
            for f, ult_ok, st, erro, ntab, lin in cur.fetchall():
                extr.append({"fonte": f, "ultimo_ok": ult_ok.astimezone(TZ).isoformat() if ult_ok else None,
                             "ultimo_status": st, "erro": (erro or "")[:300], "tabelas_24h": ntab,
                             "linhas_2h": int(lin or 0)})
        out.update(ok=True, bytes=tam, versao=ver.split(" on ")[0], camadas=camadas, extracoes=extr)
    return out


def airflow() -> dict:
    with psycopg.connect(_dsn_airflow(), connect_timeout=5) as c, c.cursor() as cur:
        cur.execute(
            """select d.dag_id, d.is_paused, r.state, r.start_date, r.end_date, d.next_dagrun_create_after
               from dag d left join lateral (
                 select state, start_date, end_date from dag_run where dag_id = d.dag_id
                 order by coalesce(start_date, run_after) desc nulls last limit 1) r on true
               where not coalesce(d.is_stale, false)
               order by d.dag_id"""
        )
        dags = [{"dag": a, "pausada": b, "estado": e, "inicio": s.astimezone(TZ).isoformat() if s else None,
                 "fim": f.astimezone(TZ).isoformat() if f else None,
                 "proxima": p.astimezone(TZ).isoformat() if p else None} for a, b, e, s, f, p in cur.fetchall()]
        cur.execute("select count(*) from dag_run where state='failed' and end_date > now() - interval '24 hours'")
        falhas = cur.fetchone()[0]
        cur.execute("select count(*) from import_error")
        imp = cur.fetchone()[0]
    return {"ok": True, "dags": dags, "falhas_24h": falhas, "erros_import": imp}


def maquina() -> dict:
    mem = {}
    for linha in Path("/proc/meminfo").read_text().splitlines():
        k, v = linha.split(":")
        mem[k] = int(v.split()[0]) * 1024
    carga = Path("/proc/loadavg").read_text().split()[:3]
    disco = shutil.disk_usage(os.environ.get("PAINEL_DISCO", "/data"))
    cert = None
    p = Path("/certs/fullchain.pem")
    if p.exists():
        try:
            info = ssl._ssl._test_decode_cert(str(p))  # noqa: SLF001
            fim = datetime.strptime(info["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            cert = {"vence": fim.astimezone(TZ).isoformat(), "dias": (fim - datetime.now(timezone.utc)).days,
                    "emissor": dict(x[0] for x in info.get("issuer", [])).get("organizationName")}
        except Exception as e:  # certificado ilegível não derruba o painel
            cert = {"erro": repr(e)}
    return {"ok": True, "mem_total": mem["MemTotal"], "mem_disp": mem["MemAvailable"],
            "swap_usado": mem["SwapTotal"] - mem["SwapFree"], "carga": carga,
            "disco_total": disco.total, "disco_livre": disco.free, "certificado": cert}


def coletar() -> dict:
    st = {"gerado_em": datetime.now(TZ).isoformat()}
    for nome, fn in (("dw", dw), ("airflow", airflow), ("maquina", maquina)):
        try:
            st[nome] = fn()
        except Exception as e:
            st[nome] = {"ok": False, "erro": repr(e)[:500]}
    return st


def gb(b) -> str:
    return f"{b / 2**30:.1f} GB"


def quando(iso) -> str:
    if not iso:
        return "nunca"
    d = datetime.fromisoformat(iso)
    seg = (datetime.now(TZ) - d).total_seconds()
    rel = f"há {int(seg // 60)} min" if seg < 3600 else f"há {seg / 3600:.1f} h" if seg < 172800 else f"há {int(seg // 86400)} d"
    return f"{d.strftime('%d/%m %H:%M')} ({rel})"


def pagina(st: dict) -> str:
    e = html.escape
    alertas = []
    for k in ("dw", "airflow", "maquina"):
        if not st[k].get("ok"):
            alertas.append(f"{k}: {st[k].get('erro')}")
    m = st["maquina"]
    if m.get("ok"):
        if m["mem_disp"] / m["mem_total"] < 0.1:
            alertas.append("memória disponível abaixo de 10%")
        if m["disco_livre"] / m["disco_total"] < 0.15:
            alertas.append("disco com menos de 15% livre")
        c = m.get("certificado") or {}
        if c.get("dias") is not None and c["dias"] < 20:
            alertas.append(f"certificado vence em {c['dias']} dias")
    a = st["airflow"]
    if a.get("ok"):
        if a["erros_import"]:
            alertas.append(f"{a['erros_import']} DAG(s) com erro de import")
        if a["falhas_24h"]:
            alertas.append(f"{a['falhas_24h']} execução(ões) com falha nas últimas 24 h")
    d = st["dw"]
    for x in d.get("extracoes", []) if d.get("ok") else []:
        if x["ultimo_status"] != "ok":
            alertas.append(f"extração {x['fonte']} falhou: {x['erro']}")

    cor = "#1a7f37" if not alertas else "#b54708"
    resumo = "Tudo certo" if not alertas else f"{len(alertas)} ponto(s) de atenção"
    blocos = []
    if m.get("ok"):
        c = m.get("certificado") or {}
        blocos.append(f"""<section><h2>Máquina (tauren)</h2><div class="kpis">
          <div><b>{gb(m['mem_total'] - m['mem_disp'])}</b><span>de {gb(m['mem_total'])} de memória em uso</span></div>
          <div><b>{e(' / '.join(m['carga']))}</b><span>carga (1, 5, 15 min) em 4 núcleos</span></div>
          <div><b>{gb(m['disco_livre'])}</b><span>livres de {gb(m['disco_total'])} em disco</span></div>
          <div><b>{c.get('dias', '?')} dias</b><span>até o certificado vencer ({e(str(c.get('emissor') or ''))})</span></div>
        </div></section>""")
    if d.get("ok"):
        cam = "".join(f"<tr><td>{e(x['camada'])}</td><td>{x['schemas']}</td><td>{x['tabelas']}</td></tr>" for x in d["camadas"])
        ext = "".join(
            f"<tr><td>{e(x['fonte'])}</td><td class='{'ok' if x['ultimo_status'] == 'ok' else 'ruim'}'>{e(x['ultimo_status'])}</td>"
            f"<td>{quando(x['ultimo_ok'])}</td><td>{x['tabelas_24h']}</td><td>{x['linhas_2h']:,}</td></tr>".replace(",", ".")
            for x in d["extracoes"]) or "<tr><td colspan=5>Nenhuma extração do Claude-byte ainda.</td></tr>"
        blocos.append(f"""<section><h2>Data warehouse</h2><p>{e(d['versao'])}, {gb(d['bytes'])}</p>
          <table><tr><th>camada</th><th>schemas</th><th>tabelas</th></tr>{cam or '<tr><td colspan=3>vazio</td></tr>'}</table>
          <h3>Claude-byte: extrações</h3>
          <table><tr><th>fonte</th><th>último status</th><th>último sucesso</th><th>tabelas em 24 h</th><th>linhas em 2 h</th></tr>{ext}</table></section>""")
    if a.get("ok"):
        linhas = "".join(
            f"<tr><td>{e(x['dag'])}</td><td class='{'ok' if x['estado'] == 'success' else 'ruim' if x['estado'] == 'failed' else ''}'>"
            f"{'pausada' if x['pausada'] else e(x['estado'] or 'sem execução')}</td><td>{quando(x['inicio'])}</td>"
            f"<td>{quando(x['proxima']) if x['proxima'] and not x['pausada'] else ''}</td></tr>" for x in a["dags"])
        blocos.append(f"""<section><h2>Airflow</h2><p>{a['falhas_24h']} falha(s) em 24 h, {a['erros_import']} erro(s) de import.
          <a href="/airflow/">Abrir o Airflow</a></p>
          <table><tr><th>DAG</th><th>última execução</th><th>quando</th><th>próxima</th></tr>{linhas}</table></section>""")
    al = "".join(f"<li>{e(x)}</li>" for x in alertas)
    return f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="300">
<title>Saúde · Meka DW</title><link rel="icon" href="/favicon.ico">
<style>body{{margin:0;font:15px/1.5 system-ui,sans-serif;color:#1d2733;background:#f6f8fa}}
header{{display:flex;align-items:center;gap:12px;padding:14px 24px;background:#fff;border-bottom:1px solid #e3e7ec}}
header a{{color:inherit;text-decoration:none;font-weight:600}} main{{max-width:1100px;margin:0 auto;padding:18px 24px}}
.estado{{padding:14px 18px;border-radius:10px;background:#fff;border-left:6px solid {cor};margin-bottom:16px}}
.estado b{{color:{cor};font-size:18px}} section{{background:#fff;border:1px solid #e3e7ec;border-radius:10px;padding:14px 18px;margin-bottom:16px}}
h2{{font-size:17px;margin:0 0 8px}} h3{{font-size:15px;margin:14px 0 6px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}}
.kpis div{{background:#f6f8fa;border-radius:8px;padding:10px 12px}} .kpis b{{display:block;font-size:20px}} .kpis span{{color:#5d6b7a;font-size:13px}}
table{{border-collapse:collapse;width:100%;font-size:14px}} th,td{{text-align:left;padding:5px 8px;border-bottom:1px solid #e3e7ec}}
th{{color:#5d6b7a;font-size:12px}} .ok{{color:#1a7f37}} .ruim{{color:#b42318;font-weight:600}}
footer{{color:#5d6b7a;font-size:12px;text-align:center;padding-bottom:18px}}</style></head><body>
<header><a href="/">← Meka DW</a><span style="color:#5d6b7a">Saúde</span></header><main>
<div class="estado"><b>{resumo}</b>{'<ul>' + al + '</ul>' if al else ''}<div style="color:#5d6b7a;font-size:13px">Atualizado em {datetime.fromisoformat(st['gerado_em']).strftime('%d/%m/%Y %H:%M')}, a cada 5 minutos. <a href="status.json">status.json</a></div></div>
{''.join(blocos)}</main><footer>Painel gerado por nuvem/painel/painel.py</footer></body></html>"""


def gravar(st: dict) -> None:
    SAIDA.mkdir(parents=True, exist_ok=True)
    for nome, conteudo in (("status.json", json.dumps(st, ensure_ascii=False, indent=1)), ("index.html", pagina(st))):
        tmp = SAIDA / f".{nome}.tmp"
        tmp.write_text(conteudo, encoding="utf-8")
        tmp.chmod(0o644)
        tmp.replace(SAIDA / nome)


if __name__ == "__main__":
    while True:
        try:
            gravar(coletar())
        except Exception:
            traceback.print_exc()
        if os.environ.get("PAINEL_UMA_VEZ"):
            break
        time.sleep(INTERVALO)
