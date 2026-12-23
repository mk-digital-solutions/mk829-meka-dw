#!/usr/bin/env bash
# Libera a 5432 do dw-db só para as origens de origens-pg (um CIDR por linha, # comenta), na
# DOCKER-USER, que é por onde passa o tráfego das portas publicadas pelo Docker (a INPUT não vê).
# Sem origem listada, a porta fica fechada. Idempotente; o dw-pg-firewall.service roda no boot.
set -euo pipefail
LISTA=${1:-/data/apps/meka-dw/dw/origens-pg}
CADEIA=DW-PG
iptables -N "$CADEIA" 2>/dev/null || iptables -F "$CADEIA"
if [ -f "$LISTA" ]; then
  { grep -vE '^\s*(#|$)' "$LISTA" || true; } | while read -r cidr _; do
    iptables -A "$CADEIA" -s "$cidr" -j RETURN
  done
fi
iptables -A "$CADEIA" -j DROP
iptables -C DOCKER-USER -p tcp -m conntrack --ctorigdstport 5432 --ctdir ORIGINAL -j "$CADEIA" 2>/dev/null \
  || iptables -I DOCKER-USER -p tcp -m conntrack --ctorigdstport 5432 --ctdir ORIGINAL -j "$CADEIA"
iptables -S "$CADEIA"
