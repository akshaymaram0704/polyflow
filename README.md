# PolyFlow — live sports markets and paper research

PolyFlow streams public Polymarket books, verifies executable quotes and lets an operator preview, submit and close simulated trades. **Find markets → review paper trade → Portfolio → Activity** is the main workflow. Research keeps NBA game-outcome experiments separate from short-term price forecasts. Neither model currently supplies validated picks or real-money orders.

The local app is a single-operator paper service. Wallet connection, public multiuser accounts and a demonstrated trading edge are unfinished. See [current results](docs/CONTINUITY_AND_NBA_RESULTS_2026-12-02.md), [NBA protocol](docs/NBA_OUTCOME_PROTOCOL.md) and [deployment status](docs/DEPLOYMENT_READINESS.md). Earlier [alpha](docs/ALPHA_ENGINE_REPORT.md) and [copy](docs/COPY_PRODUCT_REPORT.md) reports describe retained infrastructure.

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

The launcher uses `polyflow_live.db`, sports markets, the in-process worker,
and 5-second wallet polling. No Polymarket private key is needed for public data
or paper fills. SQLite tables are added at startup; existing cash/positions persist.
History starts immediately, prioritizing unsynchronized wallets in batches of 30.
A new database first discovers candidates; upstream latency can take several minutes.

1. **Find markets:** search teams or outcomes, check current buy/sell prices, spread, fees and quote age. The default 12–65¢ range excludes near-certain favorites; it does not prove an edge.
2. **Review paper trade:** initialize a simulated balance if needed, enter a budget and preview a fresh quote. Confirm explicitly to record a paper fill. No wallet or deposit is needed.
3. **Portfolio:** inspect shares, fees and profit/loss; use Preview close to sell a paper position at an independently refreshed bid.
4. **Activity:** see fills, rejected orders and their recorded reasons. Skips are separate from available market quotes.
5. **Research:** inspect model comparisons, real data coverage and freshness. Trader research and legacy configuration links are available here.
6. **Settings:** set risk limits, inspect connections and manage operator access. Pause all blocks paper entries and exits; resume explicitly in Settings.

Stopping a trader does not liquidate its positions; configured leader exits remain
tracked. Stopped inventory still reserves capital. Global/individual pause blocks
both entries and exits. Neither control silently fabricates a liquidation.

## Configuration and access

`.env.example` documents deployment settings. `run.sh` supplies local defaults;
Docker uses a separate worker; see `compose.production.yml`. Wallet copying is optional for manual paper trades.
For remote access set a strong `POLYFLOW_OPERATOR_TOKEN` on the server, then use
Settings → Connect. The UI holds this token only in memory. Local development paper access
requires localhost client/Host and same-origin requests and is disabled in production. This is a single-operator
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

### NBA current-season research

Open `/dashboard#/nba` for current-season model probabilities, exact NBA moneyline
matches, after-fee executable comparisons, injury context and the forward-test
journal. Enable the collector with `POLYFLOW_NBA_ENABLED=true` in the worker
(or the API when `POLYFLOW_RUN_WORKER_IN_API=true`). See
[measured results and current limitations](docs/NBA_CURRENT_RESULTS_2026-12-02.md).
The challenger is unvalidated against market returns; confirmed lineups and
learned player-impact adjustments remain missing. No recommendations or automatic
trades are enabled by the collection flag.
