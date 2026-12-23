#!/usr/bin/env bash
# One-shot installer / updater for Ubuntu 22.04 / 24.04
# Usage:  sudo ./deploy.sh            (first install or update)
set -euo pipefail
cd "$(dirname "$0")"

if [[ $EUID -ne 0 ]]; then echo "Run with sudo"; exit 1; fi

# 1) Docker
if ! command -v docker >/dev/null 2>&1; then
  echo ">> Installing Docker"
  apt-get update -y
  apt-get install -y ca-certificates curl
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi

# 2) .env (generated once, with random secrets)
if [[ ! -f .env ]]; then
  read -rp "Domain (e.g. order.example.com) - leave empty to use the server IP over HTTP: " DOMAIN
  SERVER_IP=$(hostname -I | awk '{print $1}')
  if [[ -n "$DOMAIN" ]]; then
    SITE_ADDRESS="$DOMAIN"; BASE_URL="https://$DOMAIN"
  else
    SITE_ADDRESS=":80"; BASE_URL="http://$SERVER_IP"
  fi
  read -rp "Superadmin email [admin@platform.local]: " SA_EMAIL
  SA_EMAIL=${SA_EMAIL:-admin@platform.local}
  SA_PASS=$(openssl rand -base64 12 | tr -d '/+=')
  cat > .env <<EOF
SITE_ADDRESS=$SITE_ADDRESS
PUBLIC_BASE_URL=$BASE_URL
DB_PASSWORD=$(openssl rand -hex 24)
JWT_SECRET=$(openssl rand -hex 48)
JWT_EXPIRE_MINUTES=720
SUPERADMIN_EMAIL=$SA_EMAIL
SUPERADMIN_PASSWORD=$SA_PASS
CREATE_DEMO_TENANT=true
COMPOSE_FILE=docker-compose.prod.yml
ALLOW_SIGNUP=true
OPENROUTER_API_KEY=
OPENROUTER_MODEL=google/gemini-3.8-flash
EOF
  chmod 600 .env
  echo
  echo "=============================================="
  echo " Superadmin: $SA_EMAIL"
  echo " Password  : $SA_PASS   (saved in .env)"
  echo "=============================================="
fi

# 3) Firewall
if command -v ufw >/dev/null 2>&1; then
  ufw allow OpenSSH >/dev/null || true
  ufw allow 80/tcp >/dev/null || true
  ufw allow 443/tcp >/dev/null || true
fi

# 4) Build & run (COMPOSE_FILE in .env selects the stack; default has its own Caddy)
COMPOSE=$(grep -E '^COMPOSE_FILE=' .env | cut -d= -f2 || true)
COMPOSE=${COMPOSE:-docker-compose.prod.yml}
docker compose -f "$COMPOSE" up -d --build
docker image prune -f >/dev/null

# 5) Daily backup at 03:00
CRON="0 3 * * * $(pwd)/backup.sh >> /var/log/qr-backup.log 2>&1"
( crontab -l 2>/dev/null | grep -v "qr-order.*backup.sh\|$(pwd)/backup.sh" ; echo "$CRON" ) | crontab -
chmod +x backup.sh

sleep 5
docker compose -f "$COMPOSE" ps
echo
echo ">> Done. Open: $(grep PUBLIC_BASE_URL .env | cut -d= -f2)/login"
