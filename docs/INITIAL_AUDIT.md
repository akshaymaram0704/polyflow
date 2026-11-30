# PolyFlow initial audit

Inspected baseline `fb77e85` from `akshaymaram0704/polyflow`, 2026-09-08.
This document records findings **before application changes**.

## Current architecture

| Stage | Exact implementation | Behavior |
|---|---|---|
| Configuration | `app/config.py:Settings`, `.env.example`, `run.sh` | Fixtures default true; launcher selects live except `offline` |
| HTTP data | `app/clients/polymarket.py:LivePolymarketClient` | Gamma `/markets`; Data `/holders`, `/trades`, `/positions`; CLOB `/price` |
| Synthetic data | `app/clients/fixtures.py:FixturePolymarketClient`, `_universe` | Seeded fake markets, wallets, positions and trades |
| Market ingestion | `app/ingestion/markets.py:sync_markets` | Active volume-ranked markets, extra soon-ending markets, heuristic sports filter |
| Trade ingestion | `app/ingestion/trades.py:sync_trades` | Latest 100 fills of 100 markets; no historical cursor |
| Wallet discovery | `app/ingestion/traders.py:_discover_wallets` | Top holders of 150 markets plus observed trade wallets, ranked by holding size |
| Position ingestion | `sync_traders` in same file | Latest 200 positions per wallet, replacement snapshots |
| Storage | `app/db/models.py` | Market, Trade, Trader, TraderPosition, TraderScore, Recommendation, Order |
| ORM / migrations | `app/db/session.py`, `app/db/base.py`, `alembic/versions/` | Async SQLAlchemy; SQLite development, asyncpg/PostgreSQL Docker; no auth models |
| Scoring | `app/scoring/ranking.py:compute_metrics`, `score_cohort`, `run_scoring` | Cross-sectional metrics on current positions; mutable score per wallet/window |
| Recommendation | `build_recommendations`, same file | Score × current capital consensus; heuristic confidence |
| Scheduling | `app/worker/pipeline.py`, `scheduler.py:build_scheduler`, `run.py` | APScheduler market/trade/position/score jobs every 5/2/15/15 minutes |
| Leaderboard service | `app/services/traders.py:leaderboard` | One score/trader join, sort by composite descending |
| Leaderboard API | `app/api/routes/traders.py:leaderboard` | Registered GET `/traders/leaderboard` in `app/main.py:create_app`; no authentication |
| Browser | `app/web/static/app.js:loadBoard`, `tradersPage` | Same-origin fetch of `/traders/leaderboard?limit=500`; cached Promise in `store.board`; display first 25 |
| Streaming | `app/clients/websocket.py:PriceStreamer`, `app/api/routes/stream.py` | CLOB market socket → Redis price keys/pubsub → `/ws/prices` → browser; prices, not wallet trade signals |
| Cache | `app/cache/redis.py` | Redis with memory fallback; memory TTL ignored and queues can overflow |
| Research demo | `app/backtesting/scenario.py:build_scenario`, `engine.py:run_backtest` | Synthetic persistent latent skill; disjoint synthetic markets, no real temporal experiment |
| Server execution | `app/api/routes/trading.py:execute` → `app/trading/executor.py:execute_recommendations` | POST `/trading/execute` → active BUY recommendations → `risk.py:plan_orders` → optional `client.py:LiveTradingClient.place_order` → Order |
| Server accounting | `app/trading/pnl.py:settle_orders`, `pnl_summary` | Submitted orders treated as holdings; marks stored shares at market prices |
| Browser copy | `app.js:buy`, `sellFraction`, `loadTraderAssets`, `updateCopyStatuses` | localStorage paper portfolio, instant spot fills, cached leader holdings; no server copy subscription |
| Browser bot | `app.js` ShayBot probability model / `evaluateBot` | Untrained momentum/value heuristic, local simulation, not a calibrated predictive model |
| Deployment / tests | `Dockerfile`, `entrypoint.sh`, `docker-compose.yml`, `.github/workflows/ci.yml`, `tests/` | API/worker/PostgreSQL/Redis; pytest synthetic SQLite; Ruff; Docker smoke |

There is no frontend framework/build, dedicated queue, multiuser authentication,
portfolio ownership model, leader-event subscription service, historical equity
ledger, order reconciliation worker, or fitted/versioned ML artifact.

## What works

The leaderboard route is registered before `/{wallet}` and its schema matches the
browser. No production URL is hardcoded in the leaderboard fetch. Same-origin
hosting needs no CORS exception. It reads persisted scores; it does not train on
request. Risk sizing has daily spend / per-order / position caps and sequential
asset deduplication. Public clients and execution clients are separated. Trading
is disabled by default. The repository includes offline tests and migrations.

## What is broken

* `app.js:load` catches errors as empty data and caches both failures and successful
  responses for the entire page lifetime. There is no leaderboard loading/error/
  empty explanation or refresh. `loadTraderAssets` also caches holdings forever.
* `normalize_trade` multiplies raw size and price before converting; numeric strings
  can raise TypeError. Numeric normalization accepts NaN/infinity. Gamma tag dicts
  can reach a VARCHAR category. Position markets outside the ingested catalog can
  violate PostgreSQL foreign keys (SQLite tests do not enable FK checks).
* Empty successful position responses leave old positions and aggregates intact;
  fetch failures are indistinguishable from empty books. Position pages truncate
  at 200. No historical snapshots survive replacement.
* Score ties have no wallet tiebreaker. Empty/disappeared traders retain scores.
  Score updates issue a SELECT per trader. Percentile computation is quadratic.
* Settlement infers resolution from a >=0.99 price even in an open market. Submitted
  orders are treated as filled. Neither fill price nor fees are reconciled.
* Execution calls the exchange before persisting an intent. Concurrent requests
  can pass the same exposure checks; network timeout is recorded as rejection even
  if the exchange accepted the order. A retry can duplicate exposure.
* Trade-deduplication uses tx/wallet/asset (not an event index), scans entire market
  history each pull, and cannot guarantee completeness under its 100-trade cap.
* Every trading endpoint is unauthenticated. If live mode is enabled, anyone who
  reaches the API can trigger the account's orders. Missing live key silently falls
  back to paper. User-facing order detail can contain raw exception strings.
* Socket price-change handling expects a top-level asset; nested price_changes
  events are missed. In-process scheduler is not shut down with API lifespan.

## What is mocked / incomplete

Fixtures are deliberately synthetic, **not** hardcoded browser leaderboard arrays.
Default .env config and a small mode chip make the distinction too easy to miss.
`/backtest` always uses a generated scenario, even in live-data mode, but the
Performance page describes it as resolved-market evidence. Browser copy fills and
ShayBot capital are a separate, cost-free local simulation. There is no pipeline
from an individual leader fill to a validated follower order. WebSocket market
prices alone do not supply leader identity.

## What is quantitatively weak

Let P denote cohort percentile, R=ROI, D=worst position loss, H=capital HHI,
C=position count, W=position win rate, Q=sizing return minus equal-weight return.

```
profitability = .6 P(R) + .4 P(total dollar PnL)
consistency   = .5 W + .3 P(mean return / population std) + .2 P(C)
sizing        = .6 P(Q) + .4 (1-H)
risk_adjusted = .6 P(mean return / downside std) + .4 (1-P(D))
composite     = .35 profitability + .25 consistency + .15 sizing + .25 risk_adjusted
```

Weights are configuration knobs, not estimated predictive coefficients. Position
returns are cross-sectional observations, not daily returns: the named Sharpe,
Sortino and drawdown do not measure portfolio time-series risk. Zero-variance books
can produce huge ratios; count rewards splitting correlated bets; tiny capital can
explode ROI; dollars reward bankroll. There is no minimum sample, time history,
recency decay, confidence interval, benchmark, cost model, or eligibility floor.
Current positions omit exited wallets and old losers; discovery favors today's
large holders. Synthetic history duplicates the same PnL in cash_pnl and
realized_pnl (thus sums twice). Live API PnL semantics must be kept explicit, not
inferred from this flawed fixture. `Trader.total_pnl` sums cash only, disagreeing
with the legacy score's cash+realized total. PercentPnl units are undocumented in
our normalized contract and fixture fractional values cannot validate live units.

Counterexamples: a one-position winner receives maximal win rate without a sample
penalty; cloning a profitable position increases count/diversification; multiplying
all capital changes profitability while returns are identical; one-time +70% masks
repeated losses when ranked by dollars. None establishes persistent skill.

## Risks and design decision

Preserve the existing app and legacy formula as a named comparison baseline.
Expose provenance/freshness. Introduce a versioned conservative evidence score
from timestamped realized observations, separate from copy execution evidence.
Unknown scores/expected returns remain null. Do not call a handpicked prior or
half-life historically calibrated. Keep research outside app request handlers;
use known-at timestamps, purged chronological folds and explicit insufficient-data
results. Add an authenticated, durable paper signal/decision/fill ledger with
finite book depth, costs, signal expiry and portfolio-wide limits. Block unsafe
legacy live execution until verified exchange idempotency/reconciliation exists.
Real funds are not part of this audit's execution scope.
