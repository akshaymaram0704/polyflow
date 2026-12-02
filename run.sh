#!/usr/bin/env bash
# PolyFlow launcher.  Usage:
#   ./run.sh          # LIVE Polymarket data (needs open internet)
#   ./run.sh offline  # synthetic fixtures (no network needed)
set -e
cd "$(dirname "$0")"

# Activate the local virtualenv if present.
if [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

if [ "${1:-}" = "offline" ]; then
  export POLYFLOW_USE_FIXTURES=true
  echo "[run.sh] Mode: OFFLINE (synthetic fixtures)"
else
  export POLYFLOW_USE_FIXTURES=false
  echo "[run.sh] Mode: PAPER execution with real public Polymarket data"
fi

if [ "${1:-}" = "offline" ]; then
  export POLYFLOW_DATABASE_URL="${POLYFLOW_DATABASE_URL:-sqlite+aiosqlite:///./polyflow_demo.db}"
else
  export POLYFLOW_DATABASE_URL="${POLYFLOW_DATABASE_URL:-sqlite+aiosqlite:///./polyflow_live.db}"
fi
export POLYFLOW_RUN_WORKER_IN_API="${POLYFLOW_RUN_WORKER_IN_API:-true}"
export POLYFLOW_MARKET_LIMIT="${POLYFLOW_MARKET_LIMIT:-500}"
# The user-facing workflow discovers sports; execution refreshes exact metadata.
export POLYFLOW_CATEGORY="${POLYFLOW_CATEGORY:-sports}"
export POLYFLOW_COPY_ENABLED="${POLYFLOW_COPY_ENABLED:-true}"
export POLYFLOW_ALPHA_CATEGORIES="${POLYFLOW_ALPHA_CATEGORIES-Sports}"
export POLYFLOW_ALPHA_ENABLED="${POLYFLOW_ALPHA_ENABLED:-true}"
export POLYFLOW_ALPHA_ROUTER_OWNS_ENTRIES="${POLYFLOW_ALPHA_ROUTER_OWNS_ENTRIES:-true}"
export POLYFLOW_ALPHA_PAPER_EXECUTE="${POLYFLOW_ALPHA_PAPER_EXECUTE:-true}"
export POLYFLOW_ALPHA_AUTO_PAPER_EXECUTE="${POLYFLOW_ALPHA_AUTO_PAPER_EXECUTE:-false}"
# Keep the first live pull gentle on Polymarket's rate limits.
export POLYFLOW_TOP_TRADERS="${POLYFLOW_TOP_TRADERS:-300}"
export POLYFLOW_HTTP_CONCURRENCY="${POLYFLOW_HTTP_CONCURRENCY:-4}"

echo "[run.sh] Category filter: ${POLYFLOW_CATEGORY:-<all>}   DB: $POLYFLOW_DATABASE_URL"
echo "[run.sh] Open http://localhost:${POLYFLOW_PORT:-8000}/  (Ctrl+C to stop)"
exec python -m uvicorn app.main:app --host 127.0.0.1 --port "${POLYFLOW_PORT:-8000}"
