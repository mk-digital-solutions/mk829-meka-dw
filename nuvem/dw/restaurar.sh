#!/usr/bin/env bash
# Restaura o DW do on-prem (pacote do recon) no dw-db da tauren.
#   ./restaurar.sh /data/apps/meka-dw/restore/<pasta do recon extraída>
# Papéis: cria os do globals.sql, menos o superusuário (admin já existe) e sem senha (as senhas
# antigas não vêm para a nuvem). Banco: pg_restore com --no-owner, dono final = admin.
set -euo pipefail
R=${1:?pasta do recon}
cd "$(dirname "$0")"
[ -f "$R/dw/dump_postgres.dump" ] || { echo "sem $R/dw/dump_postgres.dump"; exit 1; }
rel=${R#/data/apps/meka-dw/restore/}
echo "papéis"
{ grep -E '^CREATE ROLE|^ALTER ROLE' "$R/dw/globals.sql" || true; } \
  | { grep -vE 'ROLE (admin|postgres)\b' || true; } \
  | sed -E "s/ PASSWORD '[^']*'//; s/ PASSWORD 'SCRAM[^']*'//" \
  | sed -E 's/^CREATE ROLE ([^;]+);/DO $$ BEGIN CREATE ROLE \1; EXCEPTION WHEN duplicate_object THEN NULL; END $$;/' \
  | docker compose exec -T dw-db psql -U admin -d postgres -v ON_ERROR_STOP=0 -q
echo "dados (demora)"
docker compose exec -T dw-db pg_restore -U admin -d postgres --no-owner --role=admin -j 4 \
  "/restore/$rel/dw/dump_postgres.dump" 2>&1 | grep -vE 'already exists|must be owner' | tail -20 || true
docker compose exec -T dw-db psql -U admin -d postgres -X -A -F';' -c "
  select table_schema, count(*) from information_schema.tables
  where table_schema !~ '^(pg_|information_schema)' group by 1 order by 1"
docker compose exec -T dw-db psql -U admin -d postgres -c "analyze" -q
echo "restaurado"
