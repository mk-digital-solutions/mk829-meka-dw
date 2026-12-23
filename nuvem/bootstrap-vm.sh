#!/usr/bin/env bash
# Prepara a VM tauren (OCI A1, Ubuntu 24.04 arm64) para o Meka DW. Roda uma vez, como root.
# Norma, seção 14: porta única 443 (mais a 22 para operar), hardening, Docker com rotação de log,
# rede datahub-net, segredo fora do git. Idempotente: rodar de novo não estraga nada.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
timedatectl set-timezone America/Recife

# --- pacotes base e atualização automática de segurança
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg jq git unattended-upgrades fail2ban \
  iptables-persistent netfilter-persistent socat postgresql-client-16 htop ncdu
dpkg-reconfigure -f noninteractive unattended-upgrades

# --- ssh: só chave, sem root
install -d -m 755 /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/10-meka.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
X11Forwarding no
MaxAuthTries 4
EOF
systemctl reload ssh || systemctl reload sshd || true
systemctl enable --now fail2ban

# --- firewall: a imagem da OCI já rejeita tudo menos a 22; abre a 443 antes do REJECT
if ! iptables -C INPUT -p tcp --dport 443 -m state --state NEW -j ACCEPT 2>/dev/null; then
  pos=$(iptables -L INPUT --line-numbers | awk '/REJECT/{print $1; exit}')
  iptables -I INPUT "${pos:-6}" -p tcp --dport 443 -m state --state NEW -j ACCEPT
fi
netfilter-persistent save

# --- Docker do repositório oficial, log com rotação
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
cat > /etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "5" },
  "live-restore": true
}
EOF
systemctl restart docker
usermod -aG docker ubuntu
docker network inspect datahub-net >/dev/null 2>&1 || docker network create datahub-net

# --- pastas: código em /data/apps/meka-dw (rsync do repositório), segredos 700, certificados
install -d -o ubuntu -g ubuntu /data/apps/meka-dw /data/apps/meka-dw/catalogo-site /data/apps/meka-dw/restore
install -d -m 700 -o ubuntu -g ubuntu /data/apps/meka-dw/segredos
install -d -m 750 /data/certs/dw

# --- acme.sh para o certificado (TLS-ALPN-01 pela 443, sem abrir a 80)
if [ ! -x /root/.acme.sh/acme.sh ]; then
  git clone --depth 1 https://github.com/acmesh-official/acme.sh.git /tmp/acme.sh-src
  (cd /tmp/acme.sh-src && ./acme.sh --install --nocron)
  /root/.acme.sh/acme.sh --install-cronjob || true
fi

echo "bootstrap ok: $(docker --version), $(docker compose version --short)"
