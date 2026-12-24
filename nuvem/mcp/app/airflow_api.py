"""Cliente da API REST v2 do Airflow 3 (apiserver na datahub-net, sem porta publicada).

O token é o da conta local de serviço do Airflow (a mesma da CLI); quem pediu fica na auditoria do DW e, ao
disparar uma DAG, na nota da execução ("disparado por X pelo Meka Gateway"). A autorização é do MCP (papel no DW).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config


class ErroAirflow(Exception):
    pass


_lock = threading.Lock()
_token: dict = {"valor": None, "ate": 0.0}


def _pedir(metodo: str, caminho: str, corpo=None, token: str | None = None, timeout=30):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(config.AIRFLOW_URL + caminho, data=dados, method=metodo)
    req.add_header("Accept", "application/json")
    if dados is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode("utf-8", "replace")
            return json.loads(txt) if txt else {}
    except urllib.error.HTTPError as e:
        corpo_erro = e.read().decode("utf-8", "replace")[:500]
        raise ErroAirflow(f"Airflow respondeu {e.code} em {metodo} {caminho.split('?')[0]}: {corpo_erro}") from None
    except urllib.error.URLError as e:
        raise ErroAirflow(f"Airflow indisponível: {e.reason}") from None


def _tok() -> str:
    with _lock:
        if _token["valor"] and _token["ate"] > time.time():
            return _token["valor"]
        if not (config.AIRFLOW_USER and config.AIRFLOW_PASSWORD):
            raise ErroAirflow("conta de serviço do Airflow não configurada no MCP")
        r = _pedir("POST", "/auth/token", {"username": config.AIRFLOW_USER, "password": config.AIRFLOW_PASSWORD})
        _token.update(valor=r["access_token"], ate=time.time() + 20 * 60)
        return _token["valor"]


def api(metodo: str, caminho: str, corpo=None, params: dict | None = None):
    if params:
        caminho += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
    try:
        return _pedir(metodo, "/api/v2" + caminho, corpo, _tok())
    except ErroAirflow as e:
        if " 401 " in str(e):  # token vencido antes da hora: pega outro uma vez
            _token["valor"] = None
            return _pedir(metodo, "/api/v2" + caminho, corpo, _tok())
        raise


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")
