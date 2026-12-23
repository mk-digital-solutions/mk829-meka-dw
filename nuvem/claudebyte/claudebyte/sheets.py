"""Extrator do Google Sheets no lugar do source-google-sheets do Airbyte.

Lê cada aba com valueRenderOption=FORMATTED_VALUE (o texto como aparece na planilha: "R$ 1.234,56",
"50%", "31/12/2026"), porque é isso que os modelos dbt esperam (kb/04, conversao_tipos). A linha 1 é o
cabeçalho; coluna sem cabeçalho é ignorada, como no Airbyte; linha toda vazia é ignorada.
Tudo grava como varchar.
"""
from __future__ import annotations

import os
import time
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .destino import Lote, nome_airbyte

ESCOPOS = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
_servico = None


def servico():
    global _servico
    if _servico is None:
        cred = service_account.Credentials.from_service_account_file(
            os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/opt/airflow/segredos/google-sa.json"), scopes=ESCOPOS
        )
        _servico = build("sheets", "v4", credentials=cred, cache_discovery=False)
    return _servico


def _com_retentativa(fn, tentativas: int = 6):
    espera = 2.0
    for i in range(tentativas):
        try:
            return fn()
        except HttpError as e:
            status = getattr(e.resp, "status", 0)
            if status in (429, 500, 502, 503) and i < tentativas - 1:
                time.sleep(espera)
                espera = min(espera * 2, 64)
                continue
            raise


def abas(spreadsheet_id: str) -> list[str]:
    meta = _com_retentativa(
        lambda: servico().spreadsheets().get(spreadsheetId=spreadsheet_id, fields="sheets.properties.title").execute()
    )
    return [s["properties"]["title"] for s in meta.get("sheets", [])]


def ler_aba(spreadsheet_id: str, aba: str) -> tuple[list[str], list[list[Any]]]:
    """Devolve (cabeçalhos crus, linhas cruas) da aba."""
    rng = "'" + aba.replace("'", "''") + "'"
    resp = _com_retentativa(
        lambda: servico()
        .spreadsheets()
        .values()
        .get(spreadsheetId=spreadsheet_id, range=rng, valueRenderOption="FORMATTED_VALUE", majorDimension="ROWS")
        .execute()
    )
    valores = resp.get("values", [])
    if not valores:
        return [], []
    return [str(h) for h in valores[0]], valores[1:]


def lote_da_aba(spreadsheet_id: str, aba: str, schema: str, tabela: str) -> Lote:
    cab, linhas = ler_aba(spreadsheet_id, aba)
    # posição -> nome de coluna; cabeçalho vazio fica de fora; nome repetido ganha sufixo como o Airbyte (_1, _2)
    usadas: dict[str, int] = {}
    pos_nome: list[tuple[int, str]] = []
    for i, h in enumerate(cab):
        if not h.strip():
            continue
        n = nome_airbyte(h)
        if n in usadas:
            usadas[n] += 1
            n = f"{n}_{usadas[n]}"
        else:
            usadas[n] = 0
        pos_nome.append((i, n))
    colunas = [n for _, n in pos_nome]
    saida = []
    for linha in linhas:
        valores = [(str(linha[i]) if i < len(linha) and linha[i] is not None else None) for i, _ in pos_nome]
        if all(v is None or v == "" for v in valores):
            continue
        saida.append(valores)
    return Lote(schema=schema, tabela=tabela, colunas=colunas, linhas=saida)
