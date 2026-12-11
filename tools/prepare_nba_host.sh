#!/usr/bin/env bash
# Run on a new Ubuntu 24.04 host as root. Starts private API/DB; capture starts after import.
set -euo pipefail
ref="${1:?Pass the reviewed 40-character Git commit SHA}"
[[ "$ref" =~ ^[a-f0-9]{40}$ ]] || { echo 'Expected an exact Git SHA' >&2; exit 1; }
[[ "$(id -u)" == 0 ]] || { echo 'Run as root on the new server' >&2; exit 1; }
[[ ! -e /opt/polyflow ]] || { echo '/opt/polyflow already exists; refusing to replace it' >&2; exit 1; }
apt-get update
apt-get install -y docker.io docker-compose-v2 git python3
systemctl enable --now docker
git clone --no-checkout https://github.com/akshaymaram0704/polyflow.git /opt/polyflow
cd /opt/polyflow
git fetch origin "$ref"
git checkout --detach "$ref"
umask 077
python3 - <<'PY'
from pathlib import Path
import secrets
values = {
    'POLYFLOW_DB_PASSWORD': secrets.token_urlsafe(36),
    'POLYFLOW_OPERATOR_TOKEN': secrets.token_urlsafe(36),
    'POLYFLOW_NBA_ENABLED': 'true',
    'POLYFLOW_NBA_EXTERNAL_WORKER': 'true',
    # This host records NBA snapshots, not the unrelated high-volume tick stream.
    'POLYFLOW_ALPHA_ENABLED': 'false',
}
with Path('.env').open('x') as f:
    f.write(''.join(f'{k}={v}\n' for k,v in values.items()))
Path('.env').chmod(0o600)
PY
docker compose -f compose.production.yml --profile nba config --quiet
docker compose -f compose.production.yml --profile nba up -d --build api postgres redis
echo 'Private API/DB started. Import the journal and verify it BEFORE starting the NBA service.'
echo 'Operator token is stored locally in /opt/polyflow/.env; no token was printed.'
