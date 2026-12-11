# PolyFlow quantitative and execution audit

Repository: `akshaymaram0704/polyflow`. Baseline: `fb77e85`. Work date: 2026-09-08.

**Conclusion:** the project now has substantially stronger data provenance, research
boundaries, and an auditable server-owned paper-copy path. There is **no established
out-of-sample evidence of positive follower expected value**. Live submission is
unavailable. This is an engineering and research foundation, not a profitable
strategy certification or completion of the long-term production objective.

## 1. Original architecture and traced flaws

See [INITIAL_AUDIT.md](INITIAL_AUDIT.md) for the file/function/route/model map and
findings recorded before application changes. The stack remains FastAPI, async
SQLAlchemy, SQLite/PostgreSQL, Redis, APScheduler and vanilla JavaScript.

The legacy pipeline was Gamma markets → recent Data API fills/holders → current
positions → handweighted cohort score → SQL leaderboard → browser. The trading
pipeline was aggregate recommendation → fixed order budget → optional synchronous
CLOB SDK call → order row. Browser copying was a separate localStorage simulation.
There was no individual leader-event copy engine or historical equity ledger.

Meaningful verified flaws and changes:

* The leaderboard **was connected** to the correct registered GET endpoint. Its
  Promise cache never refreshed and suppressed failures into an empty array. It now
  has 60-second expiry/refresh, explicit loading, errors, empty state and retry.
* Fixtures defaulted on. Live data is now the default; explicit offline mode stays
  available. Database provenance is persisted and an incompatible source cannot
  silently overwrite it. Unlabelled existing databases require verification.
* `/backtest` used synthetic persistent latent skill even with live-data settings.
  API results, the Performance page and homepage now identify that demonstration.
* The terminal fabricated random price history and local price movement. Those
  mutations were removed. The illustrative homepage phone remains visibly labelled
  as a mockup; the local trading demo explicitly discloses idealized execution.
* Trade parsing multiplied unconverted strings; tag objects could hit text fields;
  numeric NaN/infinity survived parsing. Normalization now handles these cases.
* Successful empty position responses preserved departed holdings. They now clear
  the book; request failures preserve the previous snapshot. Live positions paginate
  completely or fail explicitly at the coverage cap; out-of-catalog market FKs
  become null, while the original market is retained by historical observations.
* Public trade identity now includes side, price, size and time in an indexed,
  atomically inserted fingerprint. Recent fetches do not scan entire market history.
  Identical fills without a public log index remain inherently ambiguous.
* Scoring updates use one existing-score read; disappeared books lose stale scores.
  Legacy percentiles are O(n log n), with deterministic wallet ties. Old
  recommendations become superseded rather than being deleted.
* Memory cache honors TTL and bounds slow subscriber queues. Nested WebSocket
  `price_changes` are handled. API lifespan shuts down its scheduler.
* Legacy live execution occurred before intent persistence and had no reliable
  uncertainty/reconciliation semantics. The unsafe execution entrypoint now returns
  disabled. All `/trading` and `/copy` operations require an operator bearer token.
* Submitted orders no longer count as confirmed holdings. Settlement requires an
  explicit closed-market winning token from CLOB, stored with its observation time.
  A price of 0.99 is never resolution proof.

## 2. Old ranking and failure cases

The unchanged legacy comparison formula is:

```
P(x) = (count(values < x) + 0.5 * count(values = x)) / cohort_size
profitability = 0.6 P(ROI) + 0.4 P(dollar PnL)
consistency   = 0.5 win_rate + 0.3 P(mean_return/std_return) + 0.2 P(position_count)
sizing        = 0.6 P(size_weighted_return-mean_return) + 0.4 (1-HHI)
risk_adjusted = 0.6 P(mean_return/downside_std) + 0.4 (1-P(worst_position_loss))
composite     = .35 profitability + .25 consistency + .15 sizing + .25 risk_adjusted
```

It uses current positions, recomputes every 15 minutes, has no eligibility floor,
no learned coefficients and no half-life. It is now explicitly a legacy snapshot
score, not a probability of skill. The old fake resolved scenario double-counted
cash and realized PnL; its fixture was corrected. Live normalized `percent_pnl` is
now derived from cash PnL / initial value, avoiding inconsistent upstream units.

A one-position winner gets perfect win rate; splitting bets inflates count and
apparent diversification; increasing bankroll changes the dollar-PnL percentile;
constant winning position returns create a huge mean/std ratio. None establishes
persistent out-of-sample skill. New tests compare steady `[.03,.04,.02,.05,.03]`
with lumpy `[-.12,-.16,.70,-.14,-.09]`, check dollar-scale invariance, and collapse
1,000 same-market observations into one opportunity. These are synthetic unit
examples, not empirical strategy performance.

## 3. Real Polymarket capture

Collection UTC: **2026-09-08 23:07:44–23:07:55**. Manifest and SHA-256 hashes are in
`research/results/20260908/evaluation.json`. Raw payloads remain under
`research/data/capture-20260908`, excluded from Git to avoid a large changing dataset.
A capture archive is supplied with the deliverables.

| Surface | Actual capture | Coverage and limits |
|---|---:|---|
| Public discovery trades | 1,000 rows | Most recent activity, not a historical universe |
| Wallet sample | 30 wallets | First distinct wallets from that activity; not people/entity resolution |
| Per-wallet recent trades | 14,831 rows | 30 requests capped at 500; overlapping discovery rows are not added as unique trades |
| Closed-position records | 8,247 rows | 167 pages; cumulative asset records, not 8,247 completed trades |
| Distinct closed-market IDs | 4,371 | Across captured closed positions |
| Closed-record event range | Jan 15–Sep 8, 2026 | Does not imply continuous observation or complete history |
| Current market metadata | 100 markets | Current catalog sample |
| Current books | 3 responses | Point observations, no historical depth path |
| Historical price requests | 3 responses | Hourly fidelity requested; insufficient for second-scale fills |

26 of 30 wallet histories hit the 300-record capture cap. Score cleaning excluded
1,683 observations/market groups for invalid/tiny capital or invalid loss/cost
relationships; repeated cumulative asset revisions are separately deduplicated.
Only 2 of these 30 wallets met the configured 20-market/30-day eligibility rule.
This is a coverage observation, not a finding that two wallets are skilled.

A separate live application smoke test ingested 9 markets and 5 holder-selected
wallets, produced score rows and rendered those actual database rows in the browser.
Those 5 wallets are a different sample from the research capture.

Public documentation checked during implementation:
[closed positions](https://docs.polymarket.com/api-reference/core/get-closed-positions-for-a-user),
[current positions](https://docs.polymarket.com/api-reference/core/get-current-positions-for-a-user),
[trades](https://docs.polymarket.com/api-reference/core/get-trades-for-a-user-or-markets),
[holders](https://docs.polymarket.com/api-reference/core/get-top-holders-for-markets),
[order books](https://docs.polymarket.com/api-reference/market-data/get-order-book),
[price history](https://docs.polymarket.com/api-reference/markets/get-prices-history),
[CLOB V2 fee changes](https://docs.polymarket.com/v2-migration).

Missing: historical book depth/spreads/fees at follower execution, complete opening
inventory, deposits/withdrawals, historical membership, reliable known-at timestamps
for retrospectively fetched cumulative records, and entity-level wallet links.
No resolution date, execution fee or historical availability is fabricated.

## 4. Exact proposed evidence score

Production calculation: `app/scoring/skill.py:skill_score`; immutable model version
`realized-nig-v1-unvalidated`. Each database run retains `SkillSnapshot` rows and
parameters. This is an analytically specified **unvalidated evidence score**, not
a trained final persistent-skill predictor.

At evaluation T, retain only observations with `event_at <= T` and `known_at <= T`.
For each `(market, asset)`, use the latest known cumulative revision. Aggregate
assets within market j: cost C_j and realized PnL P_j. Require C_j >= $10,
finite numbers and P_j >= -C_j. One wallet is the observable unit.

```
r_j = P_j / C_j
x_j = clip(log(max(0.000001, 1+r_j)), log(0.1), log(4))
w_j = 2 ^ (-(T-event_j)/90 days)
N = sum(w_j)
x_bar = sum(w_j*x_j)/N                           [0 if N=0]
kappa = 10+N
mu = N*x_bar/kappa
alpha = 3+N/2
beta = .25 + .5*sum(w_j*(x_j-x_bar)^2) + 10*N*x_bar^2/(2*kappa)
SE = sqrt(beta / ((alpha-1)*kappa))
L = mu - 1.645*SE
SkillScore = 100 / (1+exp(-L/.1))
confidence_weight = N/(10+N)
```

The prior is normal/inverse-gamma with mu0=0, kappa0=10, alpha0=3, beta0=.25.
Recency uses a power likelihood: weights reduce effective evidence as records age.
The lower bound uses a normal approximation to posterior mean uncertainty; **it is
not an empirically calibrated confidence interval**. The logistic map is only a
monotone display transformation, not a profitability probability.

Eligibility: at least 20 distinct usable markets and at least 30 days between the
earliest and latest event. Otherwise score is null. Expired production snapshots
also return null after the configured maximum age (default one hour). Sort by
score descending/null last, then wallet ascending. Legacy sort is separately
available. Capital affects raw ROI, but absolute dollar PnL is not in the score.

The 90-day half-life, clipping, prior and display scale are **explicit research
hypotheses**, not fitted/selected from favorable test results. Market grouping
reduces fill spam; correlations between different markets/categories remain
unresolved. No unsupported benchmark or alpha adjustment is forced.

Other exact reported features: aggregate ROI=sum(P)/sum(C); arithmetic mean and
median of market r; population dispersion=sqrt(mean((r-mean(r))²)); win rate=
count(r>0)/markets; HHI=sum((C_j/sum C)²); active days=distinct event dates; span=
latest minus earliest event date. Raw total loss (-100%) is retained in diagnostics
although bounded log returns are used in scoring. Portfolio Sharpe, Sortino, Calmar,
drawdown, duration, alpha and turnover cannot be recovered from these records and
remain unavailable rather than being relabelled position statistics.

## 5. Prediction target, leakage controls and models

`research/evaluate.py` builds 180-day feature windows and a 90-day prospective
closed-opportunity target: the same posterior mean log-return estimator on newly
closed assets in the following horizon. Revisions of assets already present are
excluded from the label. This target is a limited research proxy with closure
selection bias; it is not follower return or cashflow-adjusted wallet ROI.

Both event time and actual observation time must pass the cutoff. Features,
normalization and imputation are fit on earlier training cohorts. Training labels
ending at/after the next feature cutoff are purged. Validation folds select once;
the latest untouched cohort is evaluated once for the selected model. Wallets may
recur in later periods, which matches predicting followed wallets; there is no
random row split. Require five labeled nonoverlapping cohorts and sufficient rows.

| Model | Implemented comparison | Empirical out-of-sample result |
|---|---|---|
| Original PolyFlow formula | Retained in application; requires historical open books to benchmark faithfully | Not evaluated: historical open books absent |
| Total PnL, ROI, win rate | Explicit baselines | Not evaluated: zero usable past snapshots |
| Risk-adjusted opportunity return | mean return / max(.05, dispersion); not annualized Sharpe | Same |
| Quant factor | Lower-bound log-return evidence score | Same |
| Linear regression | Robust scaling + median imputation | Same |
| Ridge | alpha=10 | Same |
| Lasso | alpha=.01 | Same |
| Elastic Net | alpha=.01, l1_ratio=.5 | Same |
| Logistic | C=.1, positive-target classification | Same |
| Gradient boosted trees | 100 iterations, 7 leaves, L2=10 | Same |
| Specialized ranking models | Deferred until baseline persistence is measurable | Not evaluated |

Model fitting/purging is exercised with synthetic regression tests only. The real
capture's result is **zero usable retrospective snapshots**: its observation times
are today. Spearman/rank IC, deciles, top-versus-middle, out-of-sample hit rate and
probabilities are unavailable. No model has been promoted.

The report includes descriptive cross-sectional Spearman correlations between
current features; these are explicitly not predictive IC. Learned linear models
use regularization where applicable. Coefficients, normalization and optional
permutation importance are emitted if a real evaluable experiment is available.
SHAP/deep learning are not justified on the present evidence.

## 6. Copyability and expected follower return

Copyability currently measures **paper execution reliability**, not percentage of
alpha captured. An eligible execution attempt succeeds when at least 80% of the
requested dollars fill within the configured price guard. Given n attempts and k
successes, p=k/n and z=1.96:

```
Copyability = 100 * [p+z²/(2n)-z*sqrt(p*(1-p)/n+z²/(4n²))] / [1+z²/n]
```

Require n>=20, otherwise null. Public leaderboard aggregation collapses the same
leader event across followers to its worst capture fraction, avoiding inflated
sample counts from many followers. The engine uses the follower's own execution
history. This remains conditional on policy, capacity and paper assumptions; it
is not a transferable or calibrated future fill probability.

Expected Copy Return and Expected Copy Risk remain null. Default policy requires a
validated positive remaining edge and therefore skips entries until such a model
exists. An operator may explicitly enable **observational paper research**, disable
that requirement, and set score floors to zero to collect execution evidence. No
pretend expected-return number or heuristic consensus probability is substituted.

| Trader / sample | Leader return | Follower return | Net follower return | Max drawdown | Skill | Copyability | Slippage |
|---|---:|---:|---:|---:|---:|---:|---:|
| 30-wallet historical capture | Portfolio return unavailable | N/A | N/A | N/A | 2 eligible provisional scores | N/A | N/A |
| Public data + paper ledger | Historical ROI is a closed-cost diagnostic | Requires future fills | Requires future outcomes | Requires fresh NAV | Stored per version | Requires 20 attempts | Recorded per fill |

No paired leader/follower return table can honestly be populated from this capture.

## 7. Risk, sizing and execution architecture

```
Data API leader fill → copying.worker.poll_copy_signals → service.detect
→ CopySignal + DETECTED audit → VALIDATED → policy/risk checks → size_budget
→ timestamped CLOB book + fee schedule → ELIGIBLE → EXECUTION_ATTEMPT
→ finite-depth simulated fill → CopyFill + CopyPosition + follower cash
→ explicit leader exit / official resolution → cash settlement + realized PnL
```

No external trading API write occurs. Polling defaults to 15 seconds; it is not
subsecond streaming. Market WebSocket prices do not identify wallet trades. Wallet
polls capture a bounded 500-row recent page and report coverage caps; there is no
claim of complete event delivery during outages or bursts.

State transitions are checked and audited. Terminal states: FILLED,
PARTIALLY_FILLED, SKIPPED, FAILED, EXPIRED, CANCELLED. Paper partial remainders do
not rest as open orders. Read timeouts safely retry pending signals until expiry.
No uncertain live submission is retried: live submission is blocked entirely.

Database locking precedes reads: SQLite BEGIN IMMEDIATE or PostgreSQL advisory
transaction lock. Fill, cash, lot and decision commit atomically; one unique fill
per signal. Concurrent repeat attempts observe the terminal decision. Shared
book consumption also reserves depth across followers for the same book identity.

Controls live in `CopyPolicy` and are enforced on the backend: portfolio pause,
global pause, allowlisted/disabled leaders, disabled markets, order-dollar limit,
per-trader/market/category/total exposure limits, signal and quote age, spread,
price deviation, minimum capacity, score floors, fee availability, adverse price
buffer, daily loss bound, lifetime loss/drawdown bound, processing delay, and
inventory ownership. Unknown categories share one conservative bucket.

Let E be min(initial cash, initial cash + realized PnL), capped against current
cash+open cost; c be confidence_weight when available, or 1 only for explicitly
unscored observational research. Exposure uses all lots, including other leaders
on the same market. Proposed all-in buy budget is:

```
b = max(0, min(cash,
              max_trade_usd,
              E*trade_fraction*c,
              E*max_trader_fraction - trader_exposure,
              E*max_market_fraction - market_exposure,
              E*max_category_fraction - category_exposure,
              E*max_total_fraction - total_open_cost,
              initial_cash*daily_loss_fraction - realized_daily_losses - open_cost,
              initial_cash*drawdown_fraction - max(0, initial_cash-cash)))
```

These limits treat open cost as potentially lost. They are conservative loss
bounds, not accurately marked daily drawdown or covariance forecasts. Per-market
and category overlap is enforced; cross-market correlation estimation is deferred.
There is no leverage or Kelly sizing. Leader raw dollars do not determine budget.
Leader SELL exits the associated copied lot, bounded by actual owned shares; it
does not infer the leader's sale percentage from incomplete wallet history.

Buy limit=leader price + configured price-point deviation (capped below 1).
Sell limit=leader price - deviation. Each book level is capped by participation
(default 10%, maximum policy 25%), less consumption already reserved. Adverse
buffer adjusts execution price by default 10 bps. Fees use observed CLOB fee
parameters `rate * (p*(1-p))^exponent` per share, or explicitly confirmed zero fee;
unsupported/missing schedules skip. Budget includes fees. Prices, sizes, fees and
quote times must be finite/valid; future, stale, crossed and mismatched books fail.
Books indicate opportunity, not guaranteed real-world queue/fill availability.

Global pause atomically cancels pending paper signals; it does not claim to cancel
external exchange orders. Removing a leader prevents new copies. Existing copied
inventory is retained unless exited or explicitly resolved; pausing is not a
liquidation instruction.

## 8. Replay, latency, allocation and attribution

`research/replay.py` accepts recorded book/fee observations, timestamped frozen
rankings, leader signals and explicit resolution proofs. It selects books at or
before delayed execution, enforces quote age, pays costs, consumes finite depth,
tracks cash/inventory and refuses unsupported latency resolution. Missing marks
or unsold inventory yield an incomplete result with null portfolio return.

Allocation strategies implemented: top 1, top 5 equal, top 10 equal, quant weighted,
quant×copyability, expected-return/risk, and category-capped allocation. Missing
copyability/expected returns do not become invented weights. Portfolio caps can
limit even top-1 allocation. This offline experiment is not a claim of exact
production risk-engine parity; full portfolio replay integration remains work.

**No real strategy or latency comparison was possible.** Entries for 0, 1, 5, 15,
30, 60 and 300 seconds are null, not flat zero returns. Hourly price samples cannot
identify second-scale alpha decay or fill probability. Cumulative return, volatility,
max drawdown, capture ratio, capacity, fees, slippage and positive-period rates
cannot be presented as historical follower results. Shadow decisions preserve
inputs, policy, book, costs, reasons and fills; copied positions get realized
outcomes via exits/resolution. Counterfactual outcomes for every skipped trade and
full factor/category performance attribution are not yet implemented.

## 9. Verification and operational limits

The original suite passed 38 tests before edits. Expanded test results, migration
checks, browser checks and changed files are recorded in `VALIDATION.md`.
Meaningful coverage includes NaN/tiny capital, luck/spam/sample size, decay,
future-known data, score ties, real API schema/provenance, errors/empty/retry,
authentication, price/spread/depth/fees, duplicates, concurrent paper attempts,
partial fills, reversal, pauses, read timeouts and idempotent explicit settlement.
SQLite foreign keys are enabled; CI also contains a real PostgreSQL concurrency
case. Python's optional research dependency tests are separate from app imports.

No production database, deployment, private trading credentials or real funds
were touched. Public-data downloads and local paper/test data are separate.

## 10. Readiness and remaining work

| Component | Classification | Remaining requirement |
|---|---|---|
| Leaderboard/data contract | Improved; review/deployment validation required | Operational freshness and larger load tests |
| Skill score and model comparison | RESEARCH ONLY | Adequate point-in-time history and genuine untouched forward validation |
| Pure depth simulator | SIMULATION READY under documented assumptions | Historical book/fee coverage and empirical fill calibration |
| Server paper engine | SIMULATION READY; candidate for supervised paper trial | Continuous operational soak, reliable universe/metadata coverage, marked NAV |
| Live copying | NOT LIMITED LIVE TEST READY | Current SDK, durable signed-order identity, exchange reconciliation, cancel/partial-fill handling |
| Multiuser product | NOT PRODUCTION READY | Identity, ownership isolation, secret custody, quotas and audit access policy |

Other unresolved risks: cumulative-record revisions, survivorship, selected large
holders, correlated markets, bot/market-maker/arbitrage economics, incomplete
history, ambiguous identical public fills, rotating stream subscriptions, trade
burst completeness, exact prediction-market fee variants, UTC versus exchange
observation latency, current-price mark reliability, open-position risk and capital
flows. Skill scores have no live profitability calibration. Closed-position data
cannot reveal independent opportunities perfectly. Research history retention and
aggregate materialization need operating limits at sustained scale; the copy
transaction lock intentionally favors correctness over throughput.

## 11. Five highest-value next experiments

1. Fix a wallet universe before observation, capture full leader fills plus books,
   fee schedules and timestamps, and run 90-day prospective paper evaluation.
2. Measure net follower capture and fill calibration by observed 1/5/15/30/60/300s
   latency and order size, with capacity constraints and missing-data accounting.
3. Build cashflow-adjusted wallet/follower equity histories, then compare the
   preregistered baselines and small regularized model menu using purged folds.
4. Group exposure by event/category and empirical return correlation; compare equal
   versus conservative risk budgets without selecting on the final test period.
5. Analyze skipped versus copied opportunities and trader strategy types, including
   bots/market makers, to learn when edge disappears before followers can enter.

These experiments should determine whether copying has a robust positive net
expectation, including reporting failure if it does not.
