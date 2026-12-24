"""Constrói os modelos dbt que entraram por contribuição (MCP do Meka DW, ferramentas dbt_*).

Os arquivos ficam em dags/dbt/meka-dw/models/contrib/<camada>_<dominio>/ e são gravados pelo MCP só depois que a
proposta passa no teste isolado e na validação (governanca.dbt_propostas). Esta DAG roda no fim do
pipeline_transformacao, depois dos marts que as contribuições leem, e pode ser disparada pelo MCP logo depois de
uma aprovação. Um operador só (dbt build com seleção por pasta): com a pasta vazia o dbt não faz nada e a DAG
passa, o que um DbtTaskGroup não aceita.

Regras da casa (AGENTS.md): sem dbt deps (install_deps=False, ambiente offline) e schedule=None.
"""
import os
from datetime import datetime, timedelta

from airflow import DAG
from cosmos import ProfileConfig
from cosmos.operators.local import DbtBuildLocalOperator
from cosmos.profiles import PostgresUserPasswordProfileMapping

DBT_PROJECT_PATH = os.path.join("/opt/airflow", "dags/dbt/meka-dw")
DBT_EXECUTABLE = "/home/airflow/.local/bin/dbt"

profile_config = ProfileConfig(
    profile_name="meka_dw_postgres",
    target_name="dev",
    profile_mapping=PostgresUserPasswordProfileMapping(
        conn_id="mekadw_airflow",
        profile_args={"schema": "mart", "dbname": "postgres"},
    ),
)

with DAG(
    dag_id="dbt_contribuicoes",
    start_date=datetime(2024, 1, 1),
    schedule=None,  # disparada pela pipeline_transformacao (de hora em hora) e pelo MCP ao aplicar uma proposta
    catchup=False,
    max_active_runs=1,
    tags=["dbt", "contrib", "mcp"],
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
) as dag:
    DbtBuildLocalOperator(
        task_id="dbt_build_contrib",
        project_dir=DBT_PROJECT_PATH,
        profile_config=profile_config,
        dbt_executable_path=DBT_EXECUTABLE,
        install_deps=False,
        select=["path:models/contrib"],
    )
