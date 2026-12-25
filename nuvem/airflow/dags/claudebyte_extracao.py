"""Claude-byte: extração das fontes do Meka DW no lugar do Airbyte (kb/11).

Três DAGs, nas cadências que o Airbyte tinha (kb/02):
- claudebyte_sheets: planilhas (cronogramas e alocação), de hora em hora no :00, numa task só que lê apenas as
  planilhas editadas desde a última leitura (data do Drive) e todas a cada 6 h (3, 9, 15 e 21 h de Recife), no
  ritmo da cota do Google (rodar.rodar_sheets);
- claudebyte_flowup: MySQL do Flowup, a cada 2 h;
- claudebyte_agiliza: OData do Agilizatronik, a cada 6 h;
- claudebyte_fontes: as fontes genéricas da seção `fontes:` (MySQL, OData, API JSON, CSV por URL), cadastradas
  pela tela /claudebyte/ ou pelo MCP; roda de hora em hora no :10 e cada fonte só extrai quando a hora é múltipla
  do seu `a_cada_horas`.
O pipeline_transformacao (dbt) roda no :30 e lê o que estiver gravado.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta

from airflow.sdk import dag, task

sys.path.insert(0, "/opt/airflow/claudebyte")
from claudebyte import rodar  # noqa: E402

PADRAO = {"retries": 2, "retry_delay": timedelta(minutes=2)}


@dag(dag_id="claudebyte_sheets", schedule="0 * * * *", start_date=datetime(2026, 12, 1), catchup=False,
     max_active_runs=1, default_args=PADRAO, tags=["claudebyte", "ingestao"])
def claudebyte_sheets():
    @task(execution_timeout=timedelta(minutes=20))
    def extrair(data_interval_end=None, dag_run=None) -> dict:
        hora = data_interval_end.in_timezone("America/Recife").hour if data_interval_end else 3
        completa = hora % 6 == 3 or bool((dag_run.conf or {}).get("completa") if dag_run else False)
        return rodar.rodar_sheets(completa=completa)

    extrair()


@dag(dag_id="claudebyte_flowup", schedule="0 */2 * * *", start_date=datetime(2026, 12, 1), catchup=False,
     max_active_runs=1, default_args=PADRAO, tags=["claudebyte", "ingestao"])
def claudebyte_flowup():
    @task(execution_timeout=timedelta(minutes=30))
    def extrair() -> dict:
        return rodar.rodar_flowup()

    extrair()


@dag(dag_id="claudebyte_agiliza", schedule="0 */6 * * *", start_date=datetime(2026, 12, 1), catchup=False,
     max_active_runs=1, default_args=PADRAO, tags=["claudebyte", "ingestao"])
def claudebyte_agiliza():
    @task(execution_timeout=timedelta(minutes=20))
    def extrair() -> dict:
        return rodar.rodar_odata()

    extrair()


@dag(dag_id="claudebyte_fontes", schedule="10 * * * *", start_date=datetime(2026, 12, 1), catchup=False,
     max_active_runs=1, default_args=PADRAO, tags=["claudebyte", "ingestao"])
def claudebyte_fontes():
    @task(max_active_tis_per_dag=4, execution_timeout=timedelta(minutes=30))
    def extrair(fonte: dict, data_interval_end=None) -> dict:
        from airflow.exceptions import AirflowSkipException

        hora = data_interval_end.in_timezone("America/Recife").hour if data_interval_end else 0
        if hora % int(fonte.get("a_cada_horas") or 1):
            raise AirflowSkipException(f"{fonte['nome']} roda a cada {fonte['a_cada_horas']} h")
        return rodar.rodar_generica(fonte)

    extrair.expand(fonte=rodar.fontes_genericas())


claudebyte_sheets()
claudebyte_flowup()
claudebyte_agiliza()
claudebyte_fontes()
