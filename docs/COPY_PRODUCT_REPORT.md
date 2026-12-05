# PolyFlow copy-trading rebuild — engineering and quantitative report

Implemented in the existing repository on branch `codex/quant-copy-audit`.
Verification snapshot: **2026-09-09 03:24:16 UTC** (September 8, 10:24 PM Chicago).
The current application is **public-wallet POLLING + observed-depth PAPER execution**.
**Profitability conclusion: INSUFFICIENT EVIDENCE. Live copy submission is unavailable.**

## A. What was removed

The primary Markets, Live, Signals, ShayBot, synthetic Performance and manual-demo
experiences were replaced. Removed the old `copy.js` page and all browser-owned
portfolio/P&L state. Removed random walk price updates. The server worker operates
independently of whichever browser page is open.

Production no longer mounts legacy recommendation, synthetic backtest, old trading,
or alternate `/copy/followers` creation APIs. Their useful code and old database
rows remain for fixture regressions and historical inspection; they do not contribute
to canonical account balances. Sports-only filtering is no longer the core default.

## B. New architecture

```mermaid
flowchart LR
  H[Public closed positions] --> S[Versioned skill evidence]
  S --> D[Discover and trader detail]
  D --> A[Per-trader allocation and controls]
  S --> T[Tracked research wallets]
  A --> T
  T --> P[Public wallet polling]
  P --> E[Idempotent leader event and follower signal]
  E --> Q[Metadata and fees, then fresh executable book]
  Q --> R[Edge gate, portfolio risk and sizing]
  R --> X[Observed-depth paper fill or reasoned skip]
  X --> L[Canonical cash, lots, fills and audit ledger]
  L --> V[Fresh liquidation valuation and reconciliation]
  V --> U[Dashboard, activity and portfolio]
  E --> O[Timestamped shadow observations]
  L --> M[Matched-outcome research and disabled model artifact]
  O --> M
```

Reused `Follower`, `CopyPosition`, `CopyFill`, `CopySignal`, `CopyAudit`,
`RealizedObservation`, `SkillSnapshot` and official resolutions. Added six tables:
`tracked_traders`, `trader_allocations`, `leader_events`, `observed_quotes`,
`copy_equity`, `shadow_observations`. Migration `72514e771730` is additive.
Ranking, risk, decisions, accounting and analytics are server calculations.

## C. Main user flow

Run `bash run.sh` from the repository and open `http://127.0.0.1:8000/`.
Settings initializes simulated capital once. Discover opens a full trader page;
Copy trader opens allocation/risk configuration with the wallet already selected.
Saving immediately enrolls the wallet in polling. Activity records new decisions;
My traders and Portfolio reflect the same fills and balances.

The default per-trader expected-edge requirement abstains until a validated model
exists. Explicit **observational paper research** permits collecting fills without
asserting profitability. Automatic execution can be disabled for manual approval;
approval still requires fresh data and all risk checks.

Chrome verification created a $10,000 paper account and tested $500 allocations.
The empty first allocation was stopped; the second produced five fills into one
position. **Global pause is enabled after verification.** Settings can release it.
The cash, open position, fees and losses remain visible. These were simulated orders,
not transactions submitted to an exchange.

## D. Detection and measured latency

The configured interval is **5 seconds**, with four concurrent wallet requests.
The universe is the top 20 eligible research wallets plus configured traders and
stopped traders that still own copied inventory. History jobs are independent.
Each public `/trades` request specifies wallet, `takerOnly=false`, an overlapping
start window, a current end timestamp, and pagination. A 2,000-row coverage cap
raises an explicit error. It does not pretend to cover an overflowing window.

The public market WebSocket supplies market data; the authenticated user channel
is account-specific. Neither was treated as an arbitrary public-wallet identity
stream. This implementation therefore reports POLLING, not streaming or true live
execution. Sources: [public trades](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets),
[market channel](https://docs.polymarket.com/api-reference/wss/market),
[user channel](https://docs.polymarket.com/api-reference/wss/user).

| Observed event cohort | Events | Median detection | P95, nearest rank | Maximum |
|---|---:|---:|---:|---:|
| Entire development observation window | 113 | 137.56 s | 245.22 s | 285.76 s |
| After transaction-lock fix, from 03:15:39 UTC | 21 | 2.18 s | 4.18 s | 4.87 s |

These are small development samples, not latency guarantees. They include upstream
publication delay. Earlier stale signals were rejected, not silently copied.
Five paper fills averaged **4.78 seconds from detection to fill**. Individual
leader-event-to-fill delays ranged **3.36–9.01 seconds**.

Two measured fixes matter: public book retrieval now uses the official read-only
`POST /books`, and fees/metadata are fetched before the final book. Provider
snapshot time is preserved. A GET book response observed during development was
roughly two minutes old despite a fresh HTTP response. Also changed position-sync
writes from 100-wallet transactions to one wallet with a bulk insert, and made
score refresh operate per wallet so research does not hold the SQLite writer lock
or block the event loop across the whole universe.

Leader identities hash wallet, transaction, market, asset, event time, side,
price and quantity. Case/numeric representations are normalized. Database uniqueness
and transactional execution prevent repeated polls from creating duplicate fills.
Public data lacks a reliable log index for every fill: truly identical fills in one
transaction may be conflated. Full exchange-level identity is not claimed.

## E. Exact Quant Score

Current version: **`realized-nig-v2-loss-aware-unvalidated`**. Existing decisions
retain the model version actually used; the five smoke-test fills used v1 before
v2 was introduced. They were not rewritten as v2 results.

At evaluation time T, use only records whose event and known-at times are ≤T.
Keep the latest cumulative revision per market/outcome asset, then group assets
within a market. Exclude nonfinite/invalid basis and markets below $10 observed
cost. Preserve losses below −100% of reported basis; fees/basis rounding must not
cause losing observations to disappear.

For market i, cost Cᵢ and realized P&L Pᵢ:

```
rᵢ = Pᵢ / Cᵢ
xᵢ = clip(log(max(0.000001, 1+rᵢ)), log(0.1), log(4))
wᵢ = 2^(−age_daysᵢ / 90)
W = Σwᵢ; x̄ = Σ(wᵢxᵢ)/W
κ = 10 + W
μ = W x̄ / κ
α = 3 + W/2
β = 0.25 + 0.5 Σ[wᵢ(xᵢ−x̄)²] + 10 W x̄²/(2κ)
SE = sqrt(β / ((α−1)κ))
L = μ − 1.645 SE
Quant Score = 100 / (1 + exp(−L/0.1))
Sample weight = W/(10+W)
```

A score requires ≥20 markets spanning ≥30 days. Active days count observed close
dates. Sample weight is prior-versus-likelihood weight, **not win probability**.
The prior, half-life, clipping and display transformation are explicit unvalidated
research assumptions. No trained persistence claim or arbitrary composite weights
were substituted. Closed-position ROI excludes unsold inventory and is not account
ROI. Market dependence, discovery selection bias and bounded history remain.
The UI explains strengths, concentration/loss flags and evidence gaps.

At the verification snapshot, **578 wallets** had synchronized history, with
**136,455 stored observations/revisions**. These are not 136,455 independent trades.
History starts during startup, drains unsynchronized wallets in batches of 30,
refreshes due wallets after 30 minutes and preserves previous data on errors.
The current per-wallet fetch is bounded at 500 closed-position rows.

## F. Exact Copyability Score

Current metric is **paper fill reliability**, not alpha retention. Only observations
that reach the executable-depth evaluation stage count; earlier policy/edge rejects
do not. Insufficient-capacity evaluations contribute zero fill fraction. A success
is ≥80% requested dollars filled (or owned exit shares filled) within price limits.
With n attempts, k successes, p=k/n and z=1.96:

```
score = 100 × [p + z²/(2n) − z sqrt(p(1−p)/n + z²/(4n²))] / [1+z²/n]
```

Fewer than 20 attempts produces null. Capacity is an observed depth-based dollar
quantity. These conditional, potentially dependent attempts do not establish
unconditional fill probability. Follower capture and realized alpha decay remain
unavailable; they are not imputed into this score.

## G. Copy-vs-skip decision

Validate subscription time, identity, policy state, event age, exact market/asset,
market-open/accepting-orders status, current book and observed fees. Preserve actual
outcomes such as Under, Lakers, FaZe or No. An eligible leader sale exits only its
owned follower lot, subject to exit controls and available liquidity; no shorts.

For entries, require configured score/copyability floors, reconciliation, fresh
portfolio marks and all risk limits. Compute the size budget below. Freeze model,
policy, timestamps, current quote, spread, depth, prices and portfolio inputs in the
signal decision. Reject excessive adverse leader-price movement and spread.

The follower-return contract uses standardized features: Quant Score, Copyability,
leader price, current-minus-leader price, spread, signal age, log(1+capacity), and
log(1+requested size). A validated ridge artifact predicts net matched-round-trip
return; lower estimate = predicted mean minus its validation residual penalty.
With the positive-edge gate enabled, missing/invalid/future/unvalidated artifacts,
out-of-training-range inputs or a nonpositive lower estimate cause a skip.
There is currently **no validated enabled artifact**. Observational paper mode is
explicitly labelled and bypasses this unsupported forecast, not the execution/risk guards.

The trainer rejects synthetic outcome sources, keeps one example per market,
uses chronological 60/20/20 splits with label-horizon purges, and requires ≥160
markets plus ≥30 per split after purging. Ridge penalties 0.1/1/10/100 are selected
on validation MSE. The uncertainty deduction uses the 95th percentile of negative
validation residuals. The holdout criterion requires ≥30 selected test examples
and positive mean-return normal lower bound. Walk-forward refits start after the
validation boundary and use only previously known labels. Artifacts remain disabled
for review even if this research criterion passes; its intervals are not proven
calibrated under regime changes.

## H. Exact position sizing

Let B be the minimum of starting capital, starting capital plus realized P&L,
current marked equity, and cash plus open cost. Let c be the valid score's sample
weight; missing score uses an explicit 0.1 paper-research haircut, not full confidence.

```
requested dollars = max(0, min(
  cash, max_trade, B × trade_fraction × c,
  B × max_trader_fraction − trader exposure,
  B × max_market_fraction − market exposure,
  B × max_category_fraction − category exposure,
  B × max_total_fraction − all exposure,
  allocation − this trader's exposure,
  correlated-group remaining budget,
  remaining daily worst-case loss budget,
  remaining drawdown loss budget
))
```

Default `trade_fraction` is 1%, max trade $25, trader 10%, market 5%, category 20%,
total 50%, correlated group 20%. Global settings can tighten per-trader settings.
Fees are inside the spend budget. Under $1 is skipped; finite depth/minimum order
size may reduce or reject the fill. Leader quantity is not copied proportionally.

Kelly sizing was considered: for a binary purchase at q with calibrated win
probability p, the simplified full-Kelly stake fraction is (p−q)/(1−q). Even a
fraction of that requires a defensible p, costs and dependence assumptions. Those
inputs are unavailable here, so **no Kelly sizing is enabled**. Background:
[Kelly’s original paper](https://onlinelibrary.wiley.com/doi/abs/10.1002/j.1538-7305.1956.tb03809.x).

## I. Risk controls

- Global pause cancels pending decisions; per-trader pause blocks entries and exits.
- Stop blocks entries, preserves positions and configured exits; restarting requires allocation reconfiguration.
- Full allocation reservation, including stopped inventory; cannot shrink below owned exposure or overallocate capital.
- Available cash, per-trade, trader, market, category, total and correlated-group exposure caps.
- Unknown categories share one conservative exposure bucket. Execution refreshes category tags; the copied Liverpool market was verified as Sports.
- Daily realized losses plus all open cost are reserved as potentially lost; new spend must fit the remainder. This is deliberately stricter than a P&L-only daily stop.
- Portfolio peak-to-current drawdown, marked daily P&L and per-trader sampled drawdown limits.
- Reconciliation failure or missing/stale liquidation marks blocks new entries.
- Signal age default 60s; quote age default 10s; future timestamps rejected.
- Default adverse price movement 2¢, spread 3¢, execution slippage 2%, depth participation 10%, minimum capacity $5 and an additional 10bps adverse execution buffer.
- Market activity, accepting-orders, exact asset matching, fee validity, minimum size, finite numbers, no leverage and no synthetic short sales.
- Manual approval never bypasses revalidation, expiry or global controls.

Correlation protection uses 30-day unique market/outcome/side sets, at least ten
opportunities per wallet, and directional Jaccard ≥0.6 to form an exposure group.
Market overlap is also reported. This is **not return correlation**; cross-category
return/timing covariance and optimized correlated allocations are still incomplete.

## J. Canonical portfolio accounting

The canonical account owns cash, per-leader outcome lots, immutable fills, decisions
and audit events. An existing server account is adopted without resetting it.
Allocations reserve budget; they do not debit cash. Browser refreshes do not reset
or create money. Legacy browser and ShayBot balances are never imported.

BUY: cash decreases by notional + fees; lot cost increases by the same amount.
SELL: release weighted-average basis; cash increases by proceeds − fees; realized
P&L is proceeds − fees − released basis. Official proven resolutions settle once.

```
cash + open cost = initial capital + realized P&L
marked equity = cash + full owned quantity valued at available bid depth, less exit fees
unrealized P&L = liquidation value − open cost
```

Missing, stale or insufficient liquidation depth produces unavailable equity rather
than using entry cost or zero. Reconciliation tolerance is $0.00001. Existing Float
columns were retained; decimal-ledger migration remains a production-hardening item.
Daily metrics use UTC midnight; 30D requires an actual earlier equity baseline.
Drawdown uses persisted samples, not an invented continuous series. Current
allocation-normalized follower returns are labelled; they are not time-weighted returns.

## K. Paper execution and actual smoke-test results

Paper uses the same detection/decision/risk/sizing/ledger pipeline as the recorded
replay. It consumes real observed bid/ask levels, observed fee parameters, configured
depth participation, a price limit and adverse slippage buffer. Quantity is floored
to six decimals. A book-usage reservation prevents parallel followers from consuming
the same simulated depth repeatedly. Partial fills terminate; residuals do not rest.

Book evidence does not guarantee executable exchange liquidity. Queue priority,
future cancellations and adversarial fills are not reconstructed.

At **03:24:16 UTC**:

| Paper metric | Observed result |
|---|---:|
| Initial simulated capital | $10,000.00 |
| Fills / owned positions | 5 BUY fills / 1 aggregated position |
| Total entry spend, including fees | $125.00 |
| Cash | $9,875.00 |
| Marked equity | $9,990.51 |
| Realized P&L | $0.00 |
| Unrealized / total P&L | −$9.49 |
| Entry fees | $3.34 |
| Total return | −0.0949% |
| Ledger reconciliation | PASS |

All five copied distinct new Liverpool No leader trades. Leader price was 44¢;
current ask 45¢; simulated fill 45.045¢. Each bought approximately 54.015835 shares
and paid about $0.66857 fees. The immediate loss reflects entry deterioration,
spread and entry/estimated liquidation fees. No closed round trip or profitable
strategy result is inferred from this tiny sample.

## L. Live execution

**Not operational.** No exchange order was submitted. The old adapter cannot be
activated through production routes or trading flags. There is no working signed
submission, account/allowance verification, external order reconciliation or
UNKNOWN-state retry recovery. Paper and replay share domain abstractions; integration
of a live execution adapter into those abstractions remains P2 work.

Settings names the concrete remaining steps: implement/verify the signed adapter,
keep credentials server-side, verify account connectivity and reconciliation,
pass execution health checks, then require explicit activation. Merely adding
credentials today will not enable live copying. The paper state machine is
DETECTED → VALIDATED → ELIGIBLE → EXECUTION_ATTEMPT → FILLED/PARTIALLY_FILLED,
with SKIPPED/EXPIRED/CANCELLED/FAILED alternatives and timestamped audit transitions.
It does not pretend paper transitions are exchange acknowledgments.

## M. Actual data sources and health

- Data API public trades, holders, positions and [closed positions](https://docs.polymarket.com/api-reference/core/get-closed-positions-for-a-user).
- Gamma market metadata and market tags for execution category/activity checks.
- CLOB [read-only order books](https://docs.polymarket.com/api-reference/market-data/get-order-books-request-body), market fee parameters and official resolution evidence. Fee treatment follows observed schedules, informed by [Polymarket fees](https://docs.polymarket.com/trading/fees).
- CLOB [price history](https://docs.polymarket.com/api-reference/market-data/get-prices-history) for actual price charts. Requested one-minute fidelity is not one-second historical book coverage.

Health persists last attempt separately from last success, source, errors, request
and cycle latency. Idle, syncing, stale, API error and unavailable states remain
separate. A public-position sync failure affecting 2/300 wallets was displayed as
API ERROR while retaining 298 successful snapshots, rather than empty data.
No claim of complete market, wallet or historical coverage is made.

The documented [order-book history endpoint](https://docs.polymarket.com/resources/error-codes)
was also probed for three recently observed tokens over seven days. All returned
HTTP 200 with `count:0`. That is limited sampled coverage evidence, not a claim
that historical books are universally unavailable. Probe responses are retained.

## N. Historical follower replay and learning results

The recorded-capture replay calls **production `execute_signal`**, ledger and
settlement code in disposable databases. Selection uses the top five eligible
Quant Scores actually known at each leader event time. Replay quotes must have
both receipt/known time and provider snapshot time at/before delayed execution,
with supported observed fees and freshness. It never substitutes a future or
leader entry price. The replay policy is explicitly observational paper research.

Results and exact per-delay decisions are in `research/results/copy-rebuild/`.
Raw public capture remains local under `research/data/copy-rebuild/observations.json`,
with a committed SHA-256 manifest. Reproduce with:

```bash
python -m research.copy_validation \
  --capture research/data/copy-rebuild/observations.json \
  --output research/results/copy-rebuild
```

Every delay currently has **INCOMPLETE COVERAGE** and **null aggregate net return**:
missing contemporaneous rankings/quotes and an unclosed outcome prevent a full
strategy estimate. Different fill counts at different delays reflect sparse quote
coverage as well as decision rules; they are not an alpha-decay curve.
The 1s/5s scenarios are recorded-snapshot replays where supported, not a claim
that the deployed polling system meets one-second latency.

| Delay | Filled signals in replay | Missing quote opportunities | Aggregate net return |
|---|---:|---:|---|
| 1 s | 8 | 43 | Unavailable |
| 5 s | 8 | 41 | Unavailable |
| 15 s | 2 | 53 | Unavailable |
| 30 s | 8 | 46 | Unavailable |
| 60 s | 5 | 50 | Unavailable |

This frozen replay capture contains 114 leader events, 693 quotes, 5,741 retained score snapshots, five paper fills and zero official resolutions. Every delay also lacked selection evidence for four early events. Each replay retained one open lot.


| Evaluation stage | Result |
|---|---|
| Train | Unavailable: no eligible matched closed follower outcomes |
| Validation | Unavailable |
| Untouched test | Unavailable |
| Walk-forward | No eligible folds |
| Forward paper | Five actual observed-book entry fills; −$9.49 marked P&L at snapshot |
| Live | No orders or results |

Shadow observations retain intended horizon and actual delay from both detection
and leader time for 1/5/15/30/60-second markouts. Missed horizons remain marked
MISSED_HORIZON; unresolved quotes are not labelled realized alpha. Expected-vs-realized
calibration, trader-vs-follower capital capture and alpha-decay estimates await valid
matched outcomes. A trained profitable strategy has **not** been delivered or claimed.

## O. Application screens

1. Dashboard: canonical value/cash/P&L, actual equity, executions and feed state.
2. Discover: search/filter/sort/pagination, real evidence and evidence/status gaps.
3. Trader detail: full address, copy action, history, public position snapshot,
   real price chart, statistics, cumulative realized P&L and ranking explanation.
4. Copy configuration: allocation, price, score, latency, execution and loss controls.
5. My traders: follower-attributed exposure/returns, copied/skipped counts and controls.
6. Activity: real outcomes, prices, detection latency, fills/skips and frozen audit.
7. Portfolio: one ledger, liquidation equity, reconciliation, drawdown and execution analytics.
8. Settings: initialization, operator connection, global risk, pause and honest readiness.

There are six primary navigation items; detail/configuration are subordinate flows.

## P. Files changed

The companion `COPY_REBUILD_FILES_CHANGED.md` lists every changed file and purpose.
Key additions are `app/api/routes/product.py`, `app/db/product.py`, the discovery,
portfolio and health services, follower model/correlation modules, production replay,
follower trainer and product/research tests. Worker, client, scorer, migration,
launcher and primary frontend were refactored. README and environment examples now
match this product. Earlier audit reports are historical documents, superseded by
this report for current behavior.

## Q. Verification

- **118 Python tests passed; 1 skipped**. The skip requires an externally configured PostgreSQL test database.
- **3 JavaScript API tests passed**; frontend syntax check passed.
- Ruff lint and formatting checks passed; `git diff --check` passed.
- Additive SQLite migration upgrade/downgrade/re-upgrade and `alembic check` passed on an isolated database.
- Chrome: initialization, discovery, trader detail, real historical chart, copying,
  saved/reloaded settings, pause/resume/stop, global pause/release, activity audit,
  five real-data paper fills, canonical valuation and persisted restart state verified.
- Desktop screenshots visually checked. No current PolyFlow console errors after the
  final reload; the log retained an earlier syntax error already fixed and an unrelated tab warning.

Tests cover low samples, lucky trades, deterioration, inactivity, invalid values,
market grouping, time-aware revisions, loss preservation, model abstention, purges,
overlap, book pagination/timestamps, stale/moved/thin quotes, duplicate detection,
manual approval, risk overrides, reserved stopped inventory, partial fills, fee budgets,
shared depth, read retry, settlement idempotency and accounting identities. The new
polling integration test exercises event → metadata → fees → fresh book → decision
→ one ledger and verifies a repeated cycle creates no second fill. Test fixtures are
engineering checks; none are presented as investment performance.

## R. Remaining limitations

1. Live submission/acknowledgment/UNKNOWN-state reconciliation is unimplemented.
2. No validated expected-return model, true alpha-decay curve, matched capture ratio,
   long-term paper history or out-of-sample positive-value evidence exists yet.
3. Closed-position histories and discovery are bounded and survivor-selected. Public
   position snapshots may lag and historical categories are often Unclassified;
   full category backfill and public-wallet equity reconstruction are incomplete.
4. Correlation protection measures opportunity overlap, not calibrated return or
   timing covariance. Cross-market dependence also limits score/interval interpretation.
5. Paper fills model observed depth, not exchange queue priority or guaranteed fills.
   Exit policy closes the owned copied lot rather than reconstructing leader sale percentage.
6. SQLite/Float storage, unbounded long-term analytics reads and public API capacity
   need production-scale hardening. PostgreSQL integration was not exercised locally.
7. The measured latency cohort is small. Upstream caching/publication delays, outages,
   rate limits and overflowing trade windows can still cause skipped opportunities.
8. Browser verification covered desktop. Mobile breakpoint and full external deployment
   testing were not performed. Local access is single-operator, not multiuser tenancy.

## S. Profitability evidence

**INSUFFICIENT EVIDENCE.** Historical leader returns do not prove follower net edge.
There are five open-position paper fills, no matched closed follower outcomes,
no usable train/validation/test result and no live results. The observed follower
mark is negative after costs. This neither establishes a profitable strategy nor
proves negative long-run expected value. The implementation now records the actual
inputs, prices, execution costs and outcomes needed to investigate that question
without manufacturing a positive answer.
