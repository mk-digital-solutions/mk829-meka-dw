"""Extrator do Google Sheets no lugar do source-google-sheets do Airbyte.

Lê cada aba com valueRenderOption=FORMATTED_VALUE (o texto como aparece na planilha: "R$ 1.234,56",
"50%", "31/12/2026"), porque é isso que os modelos dbt esperam (kb/04, conversao_tipos). A linha 1 é o
cabeçalho; coluna sem cabeçalho é ignorada, como no Airbyte. Regras conferidas contra a produção em
23/12/2026: célula vazia ou só com espaços vira NULL, linha que fica toda NULL é descartada, e só entram
as colunas do catálogo da conexão do Airbyte (a lista `colunas` do fontes.yaml), na ordem da tabela que já
existe; coluna do catálogo que sumiu da planilha fica NULL. Tudo grava como varchar.
"""
from __future__ import annotations

import os
import socket
import ssl
import threading
import time
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .destino import Lote, nome_airbyte

ESCOPOS = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
ESCOPOS_DRIVE = ["https://www.googleapis.com/auth/drive.metadata.readonly"]
_local = threading.local()  # o cliente do Google (httplib2) não é seguro entre threads: um por thread
_SA = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/opt/airflow/segredos/google-sa.json")


class Cota:
    """Ritmo das leituras do Sheets, compartilhado entre as threads.

    O Google limita as leituras por minuto da conta de serviço (padrão 60, ajustável no console). Estourar
    custa um 429 e a espera exponencial (2+4+8+16+32 s) em cada thread que bateu; espaçar as chamadas sai mais
    barato. CLAUDEBYTE_SHEETS_LEITURAS_MIN define o ritmo; deixe uma folga abaixo da cota.
    """

    def __init__(self, por_minuto: float):
        self.intervalo = 60.0 / max(por_minuto, 1)
        self.proxima = 0.0
        self.trava = threading.Lock()

    def esperar(self) -> None:
        with self.trava:
            agora = time.monotonic()
            hora = max(agora, self.proxima)
            self.proxima = hora + self.intervalo
        if hora > agora:
            time.sleep(hora - agora)


cota = Cota(float(os.environ.get("CLAUDEBYTE_SHEETS_LEITURAS_MIN", "55")))


def servico():
    if getattr(_local, "servico", None) is None:
        cred = service_account.Credentials.from_service_account_file(_SA, scopes=ESCOPOS)
        _local.servico = build("sheets", "v4", credentials=cred, cache_discovery=False)
    return _local.servico


def _com_retentativa(fn, tentativas: int = 9, ritmo: Cota | None = None):
    espera = 2.0
    for i in range(tentativas):
        try:
            if ritmo:
                ritmo.esperar()
            return fn()
        except HttpError as e:
            status = getattr(e.resp, "status", 0)
            if status in (429, 500, 502, 503) and i < tentativas - 1:
                time.sleep(espera)
                espera = min(espera * 2, 64)
                continue
            raise
        except (ssl.SSLError, socket.timeout, TimeoutError, ConnectionError, OSError):
            if i == tentativas - 1:
                raise
            _local.servico = None  # conexão estragada: recria o cliente
            time.sleep(espera)
            espera = min(espera * 2, 64)


def abas(spreadsheet_id: str) -> list[str]:
    meta = _com_retentativa(
        lambda: servico().spreadsheets().get(spreadsheetId=spreadsheet_id, fields="sheets.properties.title").execute(),
        ritmo=cota,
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
        .execute(),
        ritmo=cota,
    )
    valores = resp.get("values", [])
    if not valores:
        return [], []
    return [str(h) for h in valores[0]], valores[1:]


def _letra(i: int) -> str:
    """Índice da coluna (0 = A) para a letra da planilha."""
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _valor(v: Any) -> str | None:
    if v is None:
        return None
    t = str(v)
    return None if not t.strip() else t


def ler_abas(spreadsheet_id: str, abas: list[str]) -> dict[str, tuple[list[str], list[list[Any]]]]:
    """Todas as abas numa chamada só (values.batchGet): a cota do Google é de leituras por minuto."""
    if not abas:
        return {}
    rngs = ["'" + a.replace("'", "''") + "'" for a in abas]
    resp = _com_retentativa(
        lambda: servico()
        .spreadsheets()
        .values()
        .batchGet(spreadsheetId=spreadsheet_id, ranges=rngs, valueRenderOption="FORMATTED_VALUE", majorDimension="ROWS")
        .execute(),
        ritmo=cota,
    )
    out = {}
    for aba, vr in zip(abas, resp.get("valueRanges", [])):
        valores = vr.get("values", [])
        out[aba] = ([str(h) for h in valores[0]], valores[1:]) if valores else ([], [])
    return out


def ler_planilha(spreadsheet_id: str, pedidas: list[str]) -> tuple[set[str], dict]:
    """Uma leitura só no caso comum: o batchGet direto com as abas pedidas.

    Se alguma aba não existe, o Google recusa o lote inteiro com 400 ("Unable to parse range"); só aí
    se busca a lista de abas e se lê de novo as que existem. Devolve (abas existentes, dados por aba).
    """
    if not pedidas:
        return set(), {}
    try:
        return set(pedidas), ler_abas(spreadsheet_id, pedidas)
    except HttpError as e:
        if getattr(e.resp, "status", 0) != 400:
            raise
    existentes = set(abas(spreadsheet_id))
    return existentes, ler_abas(spreadsheet_id, [a for a in pedidas if a in existentes])


def modificadas() -> dict[str, str]:
    """Data da última edição (modifiedTime do Drive) de cada planilha que a conta de serviço enxerga.

    Uma chamada por mil planilhas, na cota do Drive, que é outra e bem maior que a do Sheets. Fórmula
    volátil (AGORA(), IMPORTRANGE) muda o valor sem mudar essa data: por isso a leitura completa periódica.
    """
    cred = service_account.Credentials.from_service_account_file(_SA, scopes=ESCOPOS_DRIVE)
    drive = build("drive", "v3", credentials=cred, cache_discovery=False)
    out, pagina = {}, None
    while True:
        resp = _com_retentativa(
            lambda: drive.files()
            .list(q="mimeType='application/vnd.google-apps.spreadsheet' and trashed=false",
                  fields="nextPageToken, files(id, modifiedTime)", pageSize=1000, pageToken=pagina,
                  includeItemsFromAllDrives=True, supportsAllDrives=True, corpora="allDrives")
            .execute()
        )
        out.update({f["id"]: f["modifiedTime"] for f in resp.get("files", [])})
        pagina = resp.get("nextPageToken")
        if not pagina:
            return out


def lote_da_aba(spreadsheet_id: str, aba: str, schema: str, tabela: str, catalogo: list[str] | None = None,
                dados: tuple[list[str], list[list[Any]]] | None = None) -> Lote:
    cab, linhas = dados if dados is not None else ler_aba(spreadsheet_id, aba)
    # posição -> nome de coluna; cabeçalho vazio fica de fora. Cabeçalho repetido: como no Airbyte, todas
    # as cópias ganham a célula no nome ("NOME" em B1 e em M1 viram NOME_B1 e NOME_M1).
    from collections import Counter

    vistos = Counter(h for h in cab if h.strip())
    pos_nome: list[tuple[int, str]] = []
    for i, h in enumerate(cab):
        if not h.strip():
            continue
        pos_nome.append((i, nome_airbyte(f"{h}_{_letra(i)}1" if vistos[h] > 1 else h)))
    faltando: list[str] = []
    if catalogo:
        # o Airbyte grava só os campos do catálogo da conexão; os demais cabeçalhos da planilha ficam de fora
        permitidas = []
        for c in catalogo:
            n = nome_airbyte(c)
            if n not in permitidas:
                permitidas.append(n)
        pos_nome = [(i, n) for i, n in pos_nome if n in permitidas]
        presentes = {n for _, n in pos_nome}
        faltando = [n for n in permitidas if n not in presentes]
    colunas = [n for _, n in pos_nome] + faltando
    saida = []
    for linha in linhas:
        valores = [(_valor(linha[i]) if i < len(linha) else None) for i, _ in pos_nome]
        if all(v is None for v in valores):
            continue
        saida.append(valores + [None] * len(faltando))
    return Lote(schema=schema, tabela=tabela, colunas=colunas, linhas=saida)
