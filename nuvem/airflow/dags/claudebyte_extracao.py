"""Claude-byte: extração das fontes do Meka DW no lugar do Airbyte (kb/11).

Três DAGs, nas cadências que o Airbyte tinha (kb/02):
- claudebyte_sheets: planilhas (cronogramas e alocação), de hora em hora no :00, uma task por planilha;
- claudebyte_flowup: MySQL do Flowup, a cada 2 h;
- claudebyte_agiliza: OData do Agilizatronik, a cada 6 h.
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
    @task(max_active_tis_per_dag=6, execution_timeout=timedelta(minutes=10))
    def extrair(fonte: dict) -> dict:
        return rodar.rodar_planilha(fonte)

    extrair.expand(fonte=rodar.fontes_sheets())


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


claudebyte_sheets()
claudebyte_flowup()
claudebyte_agiliza()
