"""Claude-Metadata: aplica o catálogo (COMMENT ON) e regenera a página estática.

Roda no fim de cada pipeline_transformacao (disparada por ele) e também todo dia às 06:00,
como reserva. Os marts são recriados a cada passada e perdem o comentário, por isso a reaplicação.
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta

from airflow.sdk import dag, task


@dag(dag_id="claudemetadata_catalogo", schedule="0 6 * * *", start_date=datetime(2026, 12, 1), catchup=False,
     max_active_runs=1, default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
     tags=["claudemetadata", "catalogo"])
def claudemetadata_catalogo():
    @task(execution_timeout=timedelta(minutes=20))   # dbt compile + sqlglot na primeira vez
    def aplicar() -> str:
        r = subprocess.run([sys.executable, "/opt/airflow/catalogo/claudemetadata.py"], capture_output=True, text=True)
        print(r.stdout)
        if r.returncode:
            print(r.stderr)
            raise RuntimeError("claudemetadata falhou")
        return r.stdout

    aplicar()


claudemetadata_catalogo()
