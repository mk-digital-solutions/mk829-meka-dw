#!/usr/bin/env bash
# Copia o certificado de dw.mekatronik.com.br (o mesmo da borda) para o Postgres, que exige a chave
# com dono postgres (uid 999 na imagem) e modo 600, e recarrega a configuração. O acme.sh chama este
# script na renovação (reloadcmd de borda/emitir-certificado.sh). Roda como root.
set -euo pipefail
ORIGEM=/data/certs/dw
DESTINO=/data/certs/dw-pg
install -d -m 750 -o 999 -g 999 "$DESTINO"
install -m 644 -o 999 -g 999 "$ORIGEM/fullchain.pem" "$DESTINO/fullchain.pem"
install -m 600 -o 999 -g 999 "$ORIGEM/privkey.pem"   "$DESTINO/privkey.pem"
docker exec dw-db psql -U admin -d postgres -qAt -c "select pg_reload_conf()" >/dev/null 2>&1 || true
