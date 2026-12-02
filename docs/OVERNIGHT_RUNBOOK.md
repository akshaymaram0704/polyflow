# PolyFlow overnight run — 30 November 2026

## Scope and evidence

Starting local application commit: `f7e0314d335125ad6a6eb9d65480356d0ee86013`.
Review branch: `codex/overnight-ranking-2026-11-30`.
Remote main was `fb77e852ec88dbbbe16951a170085de1aab18bd0`; the branch also
imports the existing local application's previously unpublished changes. Review
that baseline gap separately from the overnight-only diff against `f7e0314`.
Main, deployments and order execution are unchanged.

The Codex tools run on the laptop (Darwin arm64, Mac18,1; no Actions runner
metadata). Remote execution uses standard `ubuntu-latest` GitHub-hosted runners
for this public repository, no paid machines, GPU, VPN, local mount or local
service. The workflow consumes public HTTP data and an ephemeral Actions token
for artifact retrieval. It does not require laptop credentials after launch.

The real-data pilot passed at
https://github.com/akshaymaram0704/polyflow/actions/runs/46449869489
on commit `1fed84c7774cab4b8c242c489f9851ef847fd0c0`.
Runners `GitHub Actions 1000000156` and `GitHub Actions 1000000157` independently
trained/resumed 17 trader feature rows with maximum prediction difference 0.
Dataset SHA-256: `f10c4a125683efb753a5355d0f4ba6359e2dc42a848e6586de1eeb25ac70b429`.
This is an operational Ridge fit to current descriptive evidence, not a claim of
predictive accuracy. The pilot checkpoint expires after three days.

## Data and statistical limits

Polymarket v1 Data API retired on 2 November 2026. Live verification returned
HTTP 410 for `/trades` and HTTP 200 for `/v2/trades`. The adapter now uses v2
snake-case fields and cursor pagination, preserving raw records and distinguishing
current remaining basis from lifetime closed-opportunity basis. Gamma and CLOB
endpoints retain their own contracts.

The existing local September capture contains 8,247 closed observations across
4,371 markets, with event dates 15 January–8 September 2026. Every observation was
first known on 8 September. It cannot be backdated to build earlier features, and
as of 30 November even its first 90-day label period has not matured. Raw local
history is not uploaded to Git. The remote run captures its own real data and
records hashes, timestamps, counts, failed requests and bounded histories.

The pre-registered protocol is in `OVERNIGHT_PROTOCOL.md`: actual discovery K=40,
180-day lookback, 90-day non-overlapping labels, chronological purge, at least
five mature cohorts, newest holdout frozen before evaluation, NDCG@40, current
NIG, ROI, recency30/180 and Ridge1/10/100 candidates. Current-wallet sampling,
correlated markets and incomplete histories limit inference. No historical order
books means no follower-return, fee-adjusted profitability or execution claim.
A failed availability gate is an incomplete comparison, not zero performance.
The production ranker remains unchanged. Current-model feature/inference latency
is reported separately; unexecuted candidate timings remain unavailable.

## Start the app in a separate clean checkout

```sh
git clone --branch codex/overnight-ranking-2026-11-30 https://github.com/akshaymaram0704/polyflow.git
cd polyflow
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev,research]'
cp .env.example .env
```

For a safe isolated local demo, set `POLYFLOW_TRADING_ENABLED=false`,
`POLYFLOW_COPY_ENABLED=false`, `POLYFLOW_ALPHA_ENABLED=false` and
`POLYFLOW_USE_FIXTURES=true` in that checkout's `.env`, then:

```sh
docker compose up --build -d --wait
curl --fail http://127.0.0.1:8000/health/ready
```

Open `http://127.0.0.1:8000/dashboard`. Use `POLYFLOW_USE_FIXTURES=false` for public
live ingestion, with the execution switches still false. Existing balances and
other running checkouts are not part of this disposable verification.

## Reproduce capture, pilot and checks

```sh
python -m research.collect --output research/data/new-capture --wallets 30 --pages 2
python -m research.overnight pilot --state overnight-state/pilot --wallets 20 --pages 2
python -m research.overnight resume --state overnight-state/pilot
python -m research.overnight_checks --out overnight-outputs/checks --capture overnight-state/pilot
python -m research.overnight_checks --docker --out overnight-outputs/docker
```

Docker checks require a running Docker daemon and unused ports 5432, 6379, 8000.
They write a test-only `.env` and remove their own disposable compose volumes;
run them only in a disposable clean checkout. To include PostgreSQL migrations
and concurrency checks, provide an empty isolated database URL in
`POLYFLOW_TEST_POSTGRES_URL`. SQLite, PostgreSQL, Redis, fixture mechanics and
captured-real-data replay are identified separately in the JSON check report.
No type checker or frontend build is configured; frontend API contracts use
`node --test tests/frontend/api.test.cjs`.

## Remote orchestration, checkpoints and resume

`.github/workflows/overnight-full.yml` starts on this branch when
`.github/full-run-request.json` changes. A dispatch entry is also defined; for
branches whose workflow has not reached main, use the request-marker commit.
The workflow gates initial collection on clean-checkout tests and Docker checks,
restores the proven pilot, fetches new data and trains another operational batch.
It then runs four sequential collection jobs, each limited to 125 minutes, with
three 35-minute observation batches and an artifact after each batch. Public
requests are bounded, retried up to three times, and spaced by at least 0.5s.
Forward sampling runs about every 15 minutes; heartbeat interval is five minutes.
Capture failures do not prevent independent checks or final reporting.

Seven hours of observation batches plus setup and final checks targets about
eight hours. The controller also enforces an eight-hour collection deadline,
48 MiB maximum state before new trials, and early termination after three
consecutive failed captures. Standard hosted jobs have a six-hour platform
limit; every configured job is well below that. Do not run duplicate full
workflows: concurrency queues a second request rather than cancelling work.

Download `state-*` artifacts from the Actions run into `downloaded-artifacts/`,
one subdirectory per artifact. Keep the exact tested source commit. Then:

```sh
python -m research.overnight_run restore --source downloaded-artifacts --state overnight-state
python -m research.overnight_run chunk --state overnight-state --label resumed-1 --seconds 1800 --interval 900 --wallets 30 --pages 2
python -m research.overnight_run report --state overnight-state --out overnight-outputs/report --checks not_run --docker not_run --phases not_run
```

Restore verifies every hashed file, rejects a different Actions commit, and
selects the latest valid state. Completed chunks are skipped. A resumed chunk
honors the original deadline. To explicitly authorize two more hours after it:

```sh
python -m research.overnight_run renew --state overnight-state --hours 2
python -m research.overnight_run chunk --state overnight-state --label additional-1 --seconds 1800
```

A fresh process performs the same deterministic dataset aggregation and gated
benchmark. Holdout settings are written to `benchmark/frozen-candidate.json`
before scoring; existing final results are reused and a changed freeze rejected.

`state-*` artifacts contain raw data and portable models for three days.
`app-checks`, `docker-checks`, `final-app-checks` retain exact commands, exit codes
and logs for seven days. `morning-report` includes JSON and Markdown results,
benchmark output and dataset metadata for fourteen days. Save them before expiry.
The GitHub Actions logs and job summary link the tested SHA and actual outcomes.
A launch failure still publishes a failure report. A queued workflow or local
checkpoint is never sufficient evidence for the power-off verdict.

## Storage recovery added December 1

The previous run reached its active-state guard. Before extending that state,
archive it outside the active directory and verify the archive, then compact:

```sh
python -m research.overnight_run compact --state overnight-state --archive raw-archives/previous-state.zip
python -m research.overnight_run renew --state overnight-state --hours 2
python -m research.overnight_run chunk --state overnight-state --label additional-1 --seconds 1800
```

Run compaction while collection is stopped. It refuses existing archive paths,
verifies every checkpointed file inside the ZIP before removing active raw
responses, preserves all normalized observations and manifests, and keeps the
initial/pilot raw payloads available for app replay. Completed batches remain
completed. Keep every referenced archive; removing it would discard raw evidence.
The active state records archive paths, names and SHA-256 fingerprints.

Future remote batches compact at 32 MiB before the 48 MiB guard. Each `state-*`
artifact uploads the resulting state **together with** any newly created raw
archive. Some artifacts consequently contain `overnight-state/` and
`raw-archives/` subdirectories; restore discovers `run.json` recursively. Save
both subdirectories. Canonical decoded dataset hashes remain stable across
platforms even when gzip headers differ. Heartbeats preserve completed-trial and
failure counts across job restores.
