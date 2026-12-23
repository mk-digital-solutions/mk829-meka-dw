# Airflow do Meka DW na nuvem. Mesma versão do on-prem (3.1.5); roda em arm64 (OCI A1).
FROM apache/airflow:3.1.5

USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && apt-get clean && rm -rf /var/lib/apt/lists/*
USER airflow

# Versões fixadas: o on-prem instalava sem versão (kb/07, "não limpar cache antes de fixar versões").
# Os extratores (Claude-byte) usam a API do Google Sheets, o MySQL do Flowup e OData do Agiliza.
COPY requirements.txt /requirements.txt
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" -r /requirements.txt
ENV PYTHONPATH=/opt/airflow
