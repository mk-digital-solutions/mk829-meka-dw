#!/usr/bin/env bash
# Emite (ou reemite) o certificado de dw.mekatronik.com.br por TLS-ALPN-01, com o nginx no ar.
# Roda como root na VM. A renovação também copia o certificado para o Postgres (dw/certificado-pg.sh). O acme.sh escuta na 10443 so durante a validacao; o roteador da 443
# manda para la as conexoes com ALPN acme-tls/1. A renovacao fica no cron do root.
set -euo pipefail
DOMINIO=${DOMINIO:-dw.mekatronik.com.br}
DESTINO=/data/certs/dw
ACME=/root/.acme.sh/acme.sh

[ -x "$ACME" ] || { echo "acme.sh nao instalado em /root/.acme.sh"; exit 1; }
mkdir -p "$DESTINO"
"$ACME" --set-default-ca --server letsencrypt
"$ACME" --issue --alpn --tlsport 10443 -d "$DOMINIO" --keylength ec-384 "$@" || [ $? -eq 2 ]   # 2 = ainda valido
"$ACME" --install-cert -d "$DOMINIO" --ecc \
  --fullchain-file "$DESTINO/fullchain.pem" \
  --key-file       "$DESTINO/privkey.pem" \
  --reloadcmd "docker exec borda-nginx sh -c 'nginx -t && nginx -s reload' || true; /data/apps/meka-dw/dw/certificado-pg.sh || true"
