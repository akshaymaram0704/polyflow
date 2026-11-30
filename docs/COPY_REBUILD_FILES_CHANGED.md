# Files changed in the copy-product rebuild

Relative to baseline `6a023bb9abc4d0578f4fe012bdbbf2d02d325eed`. Existing audit/research work from the baseline is retained.

| File | Purpose |
|---|---|
| `.env.example` | Current public-data paper defaults and operator setup. |
| `README.md` | Runnable setup, main copy workflow, research commands and boundaries. |
| `alembic/versions/72514e771730_copy_product_tracking_allocations_.py` | Additive six-table product migration; preserves old financial tables. |
| `app/api/routes/product.py` | Canonical account setup, discovery/detail, configuration, risk and activity APIs. |
| `app/clients/polymarket.py` | Recent wallet pagination, observed book/fee/history retrieval, real outcomes and category tags. |
| `app/clients/websocket.py` | Remove random fixture price motion. |
| `app/config.py` | Poll, history, valuation and access configuration. |
| `app/copying/reconcile.py` | Preserve settlement outcome identity in canonical audit. |
| `app/copying/risk.py` | Execution, allocation, drawdown and overlap limits. |
| `app/copying/service.py` | Per-allocation policy, fresh quote decisions, calibrated-model abstention, risk, sizing, canonical fills. |
| `app/copying/worker.py` | Prioritized wallet polling, persisted leader events, quote refresh, equity marks and shadow collection. |
| `app/db/models.py` | Register additive product schema. |
| `app/db/product.py` | Tracking, allocation, leader event, quote, equity and shadow entities. |
| `app/ingestion/history.py` | Immediate/incremental per-wallet history, revision preservation, freshness and failures. |
| `app/ingestion/traders.py` | Bulk position writes per wallet; expose partial failures; remove long writer-lock batches. |
| `app/main.py` | Immediate background history; independent polling; retire legacy production routes. |
| `app/scoring/correlation.py` | Minimum-evidence market and directional opportunity overlap. |
| `app/scoring/evidence.py` | Per-wallet score refresh yields to active copying and bounds transactions. |
| `app/scoring/follower.py` | Versioned frozen expected-return model and strict abstention contract. |
| `app/scoring/skill.py` | Version 2 retains fee/basis losses below -100% instead of discarding losers. |
| `app/services/discovery.py` | Explainable quantitative discovery, full trader history and honest metric availability. |
| `app/services/health.py` | Persist attempt/success separately; expose staleness and errors. |
| `app/services/portfolio.py` | Canonical liquidation marks, P&L, allocation reservation, drawdown and execution attribution. |
| `app/web/static/app.js` | Six-area frontend consuming server financial calculations; real charts and direct copy actions. |
| `app/web/static/copy.js` | Removed obsolete separate copy page. |
| `app/web/static/index.html` | Focused primary navigation, paper state and emergency pause. |
| `app/web/static/styles.css` | Rebuilt copy-product layout, forms, tables, status and chart styling. |
| `app/worker/pipeline.py` | Separate history, discovery and copy orchestration with visible errors. |
| `app/worker/run.py` | Standalone worker reuses immediate startup wiring. |
| `app/worker/scheduler.py` | Independent 5-second polls, immediate/history batches, marks and shadow jobs. |
| `docs/COPY_PRODUCT_REPORT.md` | A–S engineering/quantitative report with measured evidence and limitations. |
| `research/copy_validation.py` | Consistent capture and deterministic replay through production financial engine. |
| `research/follower_model.py` | Purged chronological ridge fitting, untouched test and walk-forward evaluation. |
| `research/results/copy-rebuild/capture-manifest.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/follower-model-evaluation.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/forward-roundtrips.jsonl` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/orderbook-history-probe.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/replay-15s.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/replay-1s.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/replay-30s.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/replay-5s.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/replay-60s.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `research/results/copy-rebuild/validation.json` | Measured capture/replay/model evaluation evidence; no profitability claim. |
| `run.sh` | One-command all-category public data and paper worker; separate fixture DB. |
| `tests/test_copy_product.py` | Regression coverage for financial correctness, temporal integrity or new product behavior. |
| `tests/test_copy_research.py` | Regression coverage for financial correctness, temporal integrity or new product behavior. |
| `tests/test_copying.py` | Regression coverage for financial correctness, temporal integrity or new product behavior. |
| `tests/test_evidence_api.py` | Regression coverage for financial correctness, temporal integrity or new product behavior. |
| `tests/test_skill.py` | Regression coverage for financial correctness, temporal integrity or new product behavior. |
| `docs/COPY_REBUILD_FILES_CHANGED.md` | Complete change manifest for this rebuild. |
