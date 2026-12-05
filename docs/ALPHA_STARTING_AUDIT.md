# Starting audit — alpha engine evolution

Source inspected: aee2dd6322a6a4f0baaee4cbf91f6e72b515e557, clean working tree.
This audit was written before structural changes for the alpha-engine request.

## Current architecture

One FastAPI application, SQLAlchemy SQLite/Postgres persistence, APScheduler jobs,
HTTPX public Polymarket clients, optional Redis with an in-memory fallback, and a
plain JavaScript frontend. The standalone worker reuses API worker startup.
Discovery → historical evidence → tracked wallets → CopySignal → observed books
and fees → risk → simulated fill → canonical follower ledger → sampled valuation.

## What works

- Discovery, wallet detail/history, tracking and per-trader paper configurations.
- Public wallet polling with deduplicated real trade identities/outcome labels.
- Versioned loss-aware historical Quant Score and separate conditional execution
  Copyability Score. Both disclose their statistical limitations.
- Historical cumulative-position revisions with source/event/known timestamps.
- Current CLOB REST depth and fees, stale-quote rejection, paper partial fills,
  transaction locking, idempotence, cash/basis/P&L reconciliation and resolution.
- One persistent account, allocations, global controls, activity JSON audits,
  portfolio bid-depth valuation and independent background history refresh.
- Authenticated mutations through loopback same-origin or operator token.
- Purged chronological research scaffolding, immutable captures and tests.

## Partial / absent

- Quotes are requested around copying, valuation and short shadow horizons.
  There is no continuously persisted public order-book event stream.
- PriceStreamer exists, but current startup does not run it. Its cached midpoint
  discards the provider timestamp and is unsuitable as a research recorder.
- Shadow observations cover 1/5/15/30/60 seconds after detection; actual delays
  are recorded, but no complete long-horizon markout dataset exists.
- Category/horizon skill, independence-aware consensus, fair-value models,
  opportunity routing and maker-order observation are absent.
- Quant Score is an unvalidated normal/inverse-gamma approximation over bounded
  closed-opportunity log returns. A 20-market minimum is not proof of skill.
- Copyability is a Wilson lower bound on conditional simulated depth success,
  not a calibrated probability of a resting limit order filling.
- Follower ridge model has a versioned abstaining interface and a trainer but no
  validated enabled artifact or completed out-of-sample profitability result.
- Risk overlap is directional Jaccard, not return covariance/event payoff risk.
- Every buy event can independently spend a budget; any sell attempts to exit
  the copied leader lot. No reliable proportional leader inventory reconstruction.
- Daily risk also counts all open cost as potential loss, conflating daily P&L
  with total capital at risk; 2% can cap deployed capital at $200 on $10,000.

## Mocked / paper / live

Fixtures and legacy synthetic routes exist only behind explicit fixture mode.
No random prices are used by the normal product. Public data connections are live;
all canonical executions and capital are paper. The old live client is not an
operational reconciled alpha/copy execution provider. No live orders will be enabled.
Maker queue position, live fill probability and adverse selection are untrained.

## Stored data

Markets and token mappings; public trades and wallet positions; traders and older
ranking tables; realized revisions and model snapshots; tracked wallets and
allocations; leader events; observed full books/fee schedules; copy signals,
fills, positions and audit transitions; equity samples; shadow observations;
official resolutions; feed state. Legacy order/recommendation tables are retained
but do not own the canonical product account.

## Data to add

Validated raw book/delta/trade events; sampled derived microstructure with source,
ingestion and persistence times; connection continuity and coverage; market
definition/fee proof; decision-time frozen features and model artifacts; future
markouts for selected AND skipped opportunities; category/horizon estimates;
resting-order observations and their conservative queue assumptions; calibration,
drift and honest incomplete-coverage strategy evaluations.

## Reuse and implementation order

Preserve all financial tables, copy APIs, tested simulator, auth and trader pages.
Add modules within the existing backend: market recorder; trader intelligence;
alpha/edge/router; execution observations; shared portfolio risk; research.
Start P0 collection before model training. Additive migrations only. P1 models
train only on prospectively observed, timestamp-valid labels; unsupported models
abstain. P2 observations stay explicitly simulated. External fair-value models
get provider contracts without invented data or probabilities. UI follows these
capabilities after backend correctness, with seven focused navigation entries.
