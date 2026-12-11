#!/usr/bin/env bash
# Consistent PostgreSQL backup; does not stop collection or delete older snapshots.
set -euo pipefail
cd /opt/polyflow
umask 077
mkdir -p /var/backups/polyflow
backup="/var/backups/polyflow/$(date -u +%Y%m%dT%H%M%SZ).dump"
[[ ! -e "$backup" ]] || { echo 'Backup already exists' >&2; exit 1; }
docker compose -f compose.production.yml exec -T postgres pg_dump -U polyflow -Fc polyflow > "$backup.tmp"
test -s "$backup.tmp"
mv "$backup.tmp" "$backup"
echo "Saved $backup. Keep a verified copy outside this server as well."
