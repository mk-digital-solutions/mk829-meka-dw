#!/usr/bin/env bash
# Monta as DAGs e o projeto dbt de produção na tauren, a partir do tar do recon.
#   ./montar_dags.sh /data/apps/meka-dw/restore/<pasta do recon extraída>
#
# Fonte da verdade: o que está rodando em produção (tar do home do mkadmin, que traz macros/,
# dbt_project.yml, packages.yml, dbt_packages/ e pipeline_transformacao.py que faltam no git).
# Fica de fora tudo que morre com a migração: DAGs do OpenMetadata (om_*, ingest_*, ingestion_final,
# GeraDocs) e as DAGs legadas que já estavam pausadas em produção (DBT_filtro, Teste_Gera_Doc,
# Run_Timestamp, ingesting, dbt_atividades).
set -euo pipefail
R=${1:?pasta do recon}
DEST=$(cd "$(dirname "$0")" && pwd)/dags
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
tar -xzf "$R/arquivos/home_e_etc.tar.gz" -C "$TMP" --wildcards '*Backup_Airflow/dags/*'
SRC=$(find "$TMP" -type d -path '*Backup_Airflow/dags' | head -1)
[ -d "$SRC" ] || { echo "Backup_Airflow/dags não encontrado no tar"; exit 1; }

rsync -a --omit-dir-times \
  --exclude '__pycache__' --exclude 'logs/' --exclude 'target/' --exclude 'dbt/meu_projeto/' \
  --exclude 'om_*.py' --exclude 'ingest_postgres_metadata.py' --exclude 'ingestion_final*.py' \
  --exclude 'GeraDocs.py' --exclude 'openmetadata.yaml' \
  --exclude 'DBT_filtro.py' --exclude 'Teste_Gera_Doc.py' --exclude 'Run_Timestamp.py' --exclude 'ingesting.py' \
  --exclude 'dbt_atividades.py' \
  "$SRC/" "$DEST/"

# o JWT do bot do OM sai do dbt_project.yml (o OM não existe na nuvem)
P="$DEST/dbt/meka-dw/dbt_project.yml"
[ -f "$P" ] && python3 - "$P" <<'EOF'
import re, sys
p = sys.argv[1]; s = open(p).read()
s = re.sub(r'(?m)^(\s*\S*(jwt|token)\S*\s*:\s*).*$', r'\1""', s, flags=re.I)
open(p, "w").write(s)
EOF

# ajustes da nuvem: Planilha de Gestão só depois da virada, Claude-Metadata no fim do ciclo e o
# mapa do BANCO_BI pelo Claude-byte em vez da API do Airbyte
python3 "$(dirname "$0")/ajustar_dags.py" "$DEST"

ls "$DEST"
echo "conferir: $DEST/dbt/meka-dw/{dbt_project.yml,packages.yml,macros/} e pipeline_transformacao.py"
