#!/usr/bin/env bash
# Dump the database and the uploaded pictures to ./backups, keep the last 14 days.
# Restore into an empty database:
#   gunzip -c backups/qr-XXXX.sql.gz | docker compose exec -T db psql -U qr -d qr
#   docker compose exec -T app tar xzf - -C /data < backups/qr-XXXX.uploads.tar.gz
set -euo pipefail
cd "$(dirname "$0")"
COMPOSE=$(grep -E '^COMPOSE_FILE=' .env | cut -d= -f2 || true)
COMPOSE=${COMPOSE:-docker-compose.prod.yml}
mkdir -p backups
FILE="backups/qr-$(date +%F-%H%M).sql.gz"
docker compose -f "$COMPOSE" exec -T db pg_dump -U qr -d qr | gzip > "$FILE"
docker compose -f "$COMPOSE" exec -T app tar czf - -C /data uploads > "${FILE%.sql.gz}.uploads.tar.gz"
find backups -type f -mtime +14 -delete
echo "$(date) backup ok: $FILE"
