#!/usr/bin/env bash
# Filtro da porta publicada do dw-db (47832 no host, 5432 no container), na DOCKER-USER, que é por
# onde passa o tráfego das portas publicadas pelo Docker (a INPUT não vê). O Power BI conecta direto
# dos IPs da Microsoft, que mudam, então a porta fica aberta a qualquer origem, com limite de
# conexões novas por IP: acima dele a conexão é descartada, o que torna força bruta inviável.
# origens-pg (um CIDR por linha, # comenta) lista origens isentas do limite.
# Idempotente; o dw-pg-firewall.service roda no boot.
set -euo pipefail
LISTA=${1:-/data/apps/meka-dw/dw/origens-pg}
PORTA=47832
CADEIA=DW-PG
iptables -N "$CADEIA" 2>/dev/null || iptables -F "$CADEIA"
iptables -A "$CADEIA" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
if [ -f "$LISTA" ]; then
  { grep -vE '^\s*(#|$)' "$LISTA" || true; } | while read -r cidr _; do
    iptables -A "$CADEIA" -s "$cidr" -j RETURN
  done
fi
iptables -A "$CADEIA" -m conntrack --ctstate NEW -m hashlimit --hashlimit-name dw-pg \
  --hashlimit-mode srcip --hashlimit-upto 30/minute --hashlimit-burst 60 -j RETURN
iptables -A "$CADEIA" -j DROP
# Regras antigas (5432 no host, até 24/12/2026) saem.
while iptables -D DOCKER-USER -p tcp -m conntrack --ctorigdstport 5432 --ctdir ORIGINAL -j "$CADEIA" 2>/dev/null; do :; done
iptables -C DOCKER-USER -p tcp -m conntrack --ctorigdstport "$PORTA" --ctdir ORIGINAL -j "$CADEIA" 2>/dev/null \
  || iptables -I DOCKER-USER -p tcp -m conntrack --ctorigdstport "$PORTA" --ctdir ORIGINAL -j "$CADEIA"
iptables -S "$CADEIA"
