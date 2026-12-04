# Deployment status: single-operator paper service

The local app uses real public market data and a simulated ledger. It does not provide validated game picks, separate customer accounts or wallet-connected order execution. `GET /health/product` reports these limits explicitly. `GET /health/ready` returns HTTP 503 when database or required production Redis connectivity fails. `/health` only proves the HTTP process is alive.

## Container deployment candidate

`compose.production.yml` separates API, worker, PostgreSQL and Redis. API startup runs Alembic before the worker starts; the worker exits if its persistent market recorder dies so the container restart policy can recover it. Volumes retain data across restarts. No database/cache port is published. The API binds to the host loopback address; this file does not publish a public site.

On a persistent Linux host with Docker Compose, supply a unique URL-safe database password and a separate strong operator token through the host's secret-management process. Do not commit values. Then run:

```sh
docker compose -f compose.production.yml config --quiet
docker compose -f compose.production.yml up -d --build
curl --fail http://127.0.0.1:8000/health/ready
curl --fail http://127.0.0.1:8000/health/product
docker compose -f compose.production.yml logs --tail=100 worker
```

Required environment names: `POLYFLOW_DB_PASSWORD`, `POLYFLOW_OPERATOR_TOKEN`. The database password is interpolated into a URL, so use URL-safe characters. Docker Compose requires nonempty values. An operator connects with the token through Settings. Production disables implicit localhost write access even behind a reverse proxy.

For a remote operator, place the entire service behind an authenticated HTTPS reverse proxy or private network. Read endpoints expose the single shared research ledger; the in-app operator token protects mutations and is not multiuser login. Do not publish those read endpoints to the internet as a customer service. Configure host backups and verify restoration, monitor market/REST feed freshness and recorder restarts, and alert on storage growth. Existing bounded research runs have hit storage limits, so indefinite tape collection needs retention/archival and disk budgets.

## Deployment limitations

The local preview and local general market recorder stop if this laptop powers off.
The NBA collector moved to a private Azure for Students VM on December 3; its
capture and settlement jobs continue independently. See `AZURE_FREE_HOSTING.md`
for spending protection, journal migration, private access and verified backup
restoration. Public TLS, customer accounts and wallet execution remain unfinished.
The CI configuration includes Compose validation and a container build/smoke test;
check the actual revision's run before claiming CI passed. An isolated production
Compose smoke passed PostgreSQL/Redis readiness, migrations, authenticated setup,
denied anonymous portfolio access and public market ingestion on December 2.

Sites hosting is not a direct fit: the current application is Python/FastAPI with a persistent worker and PostgreSQL; Sites supports static output or a JavaScript Cloudflare Worker. Keep the existing container architecture unless deliberately migrating it.

## Before a public wallet product

Implement per-user authentication and isolated balances/history; bind wallet ownership through signed challenges; use user-controlled signing; reconcile orders, fills, cancellations and ambiguous network outcomes; enforce per-user and per-event risk controls; validate actual access and settlement rules; and pass independent security/production smoke checks. The existing legacy execution adapter is not connected to this paper ledger. Setting an environment switch does not turn this into a ready wallet product.

## Research reproduction

```sh
python -m research.record_sports --state /path/to/new-tape --minutes 20 --markets 20
python -m research.price_training --database /path/to/new-tape/tape.db --out /path/to/new-price-evaluation
python -m research.nba_outcomes --source /path/to/nba-source --out /path/to/new-nba-evaluation --collect
```

NBA collection resumes verified monthly files. A completed frozen experiment is reused, not tuned again; changing its data/code requires a new output directory. Preserve source manifests and immutable DB snapshots. See `NBA_OUTCOME_PROTOCOL.md` and `PRICE_PILOT_PROTOCOL.md` for target definitions, baselines, split rules and promotion limits.


## NBA availability worker

With `POLYFLOW_NBA_ENABLED=true`, the worker polls RotoWire lineups each minute,
compares exact NBA moneylines every 30 seconds, attempts official NBA PDF discovery
every five minutes, and refreshes prior-player role facts every six hours. Docker
includes the optional `nba` dependencies. Retain the NBA archive volume. Direct NBA
index access returned HTTP 403 locally; a bounded fallback verifies current/past
quarter-hour PDFs from the accessible official public host. Every PDF header must
match its requested timestamp. Failed fetches do not refresh an old report's timestamp. Incomplete/stale sources disable the separate availability challenger.
See `NBA_AVAILABILITY_RESULTS_2026-12-02.md` for the negative first experiment result,
source limitations and exact reproduction procedure.

## December 3 continuity update

See `NBA_RECORDING_RECOVERY_2026-12-03.md` and `NBA_HOSTING.md` for the isolated NBA
supervisor, checksummed journal migration, private Docker profile and hosting setup.
Local recovery was installed first. The later student-host cutover transferred
67 journal records exactly and disabled the local NBA supervisor. No payment card,
pay-as-you-go upgrade or public app endpoint was added. Only the NBA services are
enabled on the small cloud host; the high-volume market worker and model fitting
remain separate.
