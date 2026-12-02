> **Career-fair paper demo:** See [the demo guide](docs/CAREER_FAIR_GUIDE.md) for the trained model, browser-tested paper workflow and actual validation results. Run `bash run.sh`, then open `/dashboard#/research`. The model is experimental and has not beaten its no-move baseline on the recorded test period.

# PolyFlow — quantitative alpha + execution research

PolyFlow records public market events and evaluates smart-money and complete-set
opportunities: **Observe → alpha → net edge → shared risk → paper execution →
markouts and accounting**. The navigation is Dashboard, Opportunities, Traders,
Activity, Portfolio, Research, Settings. Trader research and configurations remain.

**Operational mode: public-wallet POLLING and observed-depth PAPER execution.**
Live alpha orders are unavailable. Profitability evidence is **INSUFFICIENT**.
The launcher makes the alpha router own new entries; wallet buys become evidence.
Existing copy exits and the canonical paper ledger remain. Directional/maker models
abstain until supported; verified complete sets have a guarded paper-only provider.
See [the alpha report](docs/ALPHA_ENGINE_REPORT.md) and
[starting audit](docs/ALPHA_STARTING_AUDIT.md). The earlier
[copy report](docs/COPY_PRODUCT_REPORT.md) documents reused infrastructure.

## Run locally

```bash
cd /path/to/polyflow
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev,research]'
bash run.sh
```

Open **http://127.0.0.1:8000/**. Keep that terminal running. Ctrl+C stops it.
For an existing prepared checkout, only `cd ...` and `bash run.sh` are needed.
Use `POLYFLOW_PORT=8001 bash run.sh` if port 8000 is already occupied.

The launcher uses `polyflow_live.db`, all market categories, the in-process worker,
and 5-second wallet polling. No Polymarket private key is needed for public data
or paper fills. SQLite tables are added at startup; existing cash/positions persist.
History starts immediately, prioritizing unsynchronized wallets in batches of 30.
A new database first discovers candidates; upstream latency can take several minutes.

1. Settings → initialize simulated capital once. Existing capital cannot be reset.
2. Traders → inspect wallet history, Quant, Copyability and category/horizon evidence.
3. Track / configure → preserve tracking and legacy copy controls.
4. Opportunities → inspect net-edge evaluations and frozen decision audits.
5. Research → inspect feed latency, markout coverage and unavailable models.
6. Activity explains each fill/skip and exposes its complete decision audit.
7. Portfolio shows the same server cash, positions, fees and marked equity.
8. Pause all cancels pending decisions; release it explicitly in Settings.

Stopping a trader does not liquidate its positions; configured leader exits remain
tracked. Stopped inventory still reserves capital. Global/individual pause blocks
both entries and exits. Neither control silently fabricates a liquidation.

## Configuration and access

`.env.example` documents deployment settings. `run.sh` supplies local defaults;
Docker uses a separate worker and requires `POLYFLOW_COPY_ENABLED=true` in `.env`.
For remote access set a strong `POLYFLOW_OPERATOR_TOKEN` on the server, then use
Settings → Connect. The UI holds this token only in memory. Local paper access
requires localhost client/Host and same-origin requests. This is a single-operator
application, not multiuser account isolation.

The supported account API is `/product/*`. Legacy synthetic recommendation,
backtest, execution, and alternate portfolio-creation routes are only mounted in
explicit fixture mode; their retained code is for regression tests.

Use a distinct synthetic database for offline engineering demos:

```bash
bash run.sh offline # defaults to polyflow_demo.db; paper polling is disabled
```

Never combine synthetic evidence and public observations. Data source checks
reject incompatible ingestion. Back up any existing database before migration.
PostgreSQL deployments use `alembic upgrade head`; migration `f834277765c1` adds
the alpha tape, samples, labels, decisions, models and order observations without
dropping or replacing existing ledgers.
The product adopts the existing canonical server account, not local-storage P&L.
For an old SQLite database already created by `create_all`, validate the schema
before stamping an Alembic revision; do not blindly rerun create-table migrations.

## Research and verification

```bash
pytest -q
node --test tests/frontend/api.test.cjs
node --check app/web/static/app.js
ruff check .
ruff format --check .
python -m research.copy_validation --database polyflow_live.db --output research/results/local-copy
python -m research.follower_model --input forward-roundtrips.jsonl --output model.json
python -m research.alpha --database polyflow_live.db --output research/results/alpha-local
POLYFLOW_DATABASE_URL=sqlite+aiosqlite:///./polyflow_live.db python -m research.register_alpha research/results/alpha-local/evaluation.json
python -m research.archive_alpha --database polyflow_live.db --output research/data/capture.jsonl.gz
```

For a bounded sports price experiment, use a **new** state and output directory:

```bash
python -m research.record_sports --state research/data/sports-session --minutes 20 --markets 20
python -m research.price_training --database research/data/sports-session/tape.db --out research/results/sports-session
```

The recorder uses an isolated database with orders disabled. Its receipt reports
`completed` only after queued writes finish; persistence errors fail the run.
The fixed selection and recorder source hashes are saved in `universe.json`.
See [the price pilot protocol](docs/PRICE_PILOT_PROTOCOL.md) for the unchanged
chronological split, label freshness rules, baselines and promotion restrictions.
Use a new output directory for a new experiment; frozen results cannot be retuned.

Research shows the stored tape's dates, recorder state and measurement window.
`HISTORICAL DATA` means no book sample arrived in the last 30 seconds; it does not
erase earlier model results. Market activity compares prices within each outcome.
New model reports show sample exclusions and nonzero moves in every split.
Trade-anchored markouts are separate from the pilot's book-to-book examples, so
an empty markout table does not imply that the price dataset is empty.

The copy replay invokes the production decision, risk, fill and accounting engine
at 1/5/15/30/60-second delays. Missing contemporaneous selection, known quotes, fees,
or completed outcomes prevents an aggregate-return claim. Current history is never
backdated. The fitted ridge artifact remains disabled pending prospective review.
Training requires actual matched follower outcomes, at least 160 distinct markets,
chronological splits, label-horizon purges and separate test/walk-forward reports.

Historical price charts use CLOB price history, not random motion or reconstructed
leader returns. A closed-position P&L curve is labelled accordingly; it cannot
establish the leader's account equity, drawdown or Sharpe ratio. The Quant Score
is a conservative, unvalidated evidence index. Copyability currently measures
observed paper fill reliability, not remaining alpha.

Known limitations include partial upstream discovery/history coverage, variable
publication/polling latency, sparse matched outcomes, unresolved cross-market
return correlation and unavailable live submission/unknown-order reconciliation.
All are documented in the reports; unavailable financial metrics stay null.

The recorder targets 20 markets / approximately 40 tokens, prioritizing owned and
recently tracked markets, then liquidity. It preserves raw full books/deltas/trades,
plus activity-driven samples at most once per second per asset. Samples retain the
top 20 levels per side and full visible-depth aggregates. Source, receipt and storage
times differ. Snapshot source age is not purely network latency. Reconnects reset
book continuity; missing labels and uncertain maker fills remain explicitly missing.

The SQLite capture exporter streams one consistent snapshot to gzip without deleting
data. Review disk use before increasing coverage; large deployments need partitioned
storage/retention and one recorder owner. Do not run two schedulers on the same DB.
Research artifacts stay disabled when registered. No automatic daily retraining or
live-model promotion occurs. Run `POLYFLOW_ALPHA_ROUTER_OWNS_ENTRIES=false` only for
an explicitly isolated legacy-copy experiment with its own database.
