# PolyFlow alpha + execution engine — implementation and evidence

September 9, 2026. This is an implementation report, not a profitability claim.

**Profitability verdict: INSUFFICIENT EVIDENCE.** Public market collection, frozen decisions, markouts, conservative execution observations, research contracts, and a guarded paper complete-set provider now exist in the actual repository. No predictive model has enough independent executable observations to be enabled. No live alpha execution is available. The existing paper account and its losing position were preserved.

The starting source was `aee2dd6322a6a4f0baaee4cbf91f6e72b515e557` on `codex/quant-copy-audit`. The accompanying delivery manifest identifies the final implementation commit. The initial audit was written before restructuring. This report distinguishes implemented mechanisms from measured performance and from work that still requires data or additional engineering.

## 1. Current architecture audit

The starting application already had FastAPI, SQLAlchemy, SQLite/Postgres support, APScheduler, HTTPX public clients, optional Redis, and a plain JavaScript frontend. Its functional path was discovery → historical evidence → tracked wallets → copy signals → current books/fees → risk → paper fills → one follower ledger → portfolio valuation.

Working infrastructure included real trader discovery/history, loss-aware Quant evidence, conditional Copyability, tracked configurations, deduplicated wallet polling, finite-depth paper fills, transaction locks, idempotence, official resolution processing, bid-depth portfolio marks, authorization, and activity audits. These were reused.

Partial components included historical selection coverage, short post-detection quote observations, the abstaining follower model, overlap-based risk, and public-history coverage. `PriceStreamer` existed but was not running as a persistent recorder. There was no continuously stored market event stream, unified opportunity router, category/horizon timing evidence, or maker observation system. Legacy synthetic routes existed behind fixture mode. Real-money alpha execution was absent.

Two existing risk/behavior limitations mattered: the daily risk setting also capped all open cost, and an observed leader sale attempted to close the copied lot rather than reliably reconstructing a proportional leader exit. See `ALPHA_STARTING_AUDIT.md` for the pre-change inventory.

## 2. Architecture changes

The six responsibilities are modules inside the existing application, not six deployed services:

| Responsibility | Implementation |
|---|---|
| Market data | `app/alpha/feed.py`, definitions, raw tape, derived books, existing wallet/history clients |
| Trader intelligence | Existing `app/scoring/skill.py`; `app/alpha/intelligence.py`; persisted specialization |
| Alpha | `models.py`, `edge.py`, `router.py`, deterministic complete sets |
| Execution | Existing simulator and ledger; `orders.py`, `execution.py`, provider interfaces |
| Portfolio/risk | Existing follower/copy financial tables, `CopyPolicy`, shared locking and portfolio checks |
| Research | `research/alpha.py`, execution calibration contracts, risk bootstrap, immutable capture/export |

The launcher makes the alpha router own new entries. Wallet buys remain recorded evidence; they no longer independently trigger legacy copy purchases in this mode. Existing configurations and owned-position exits remain. Global pause still applies. Directional and maker execution are gated; the only new executable strategy is the guarded paper complete-set basket.

Navigation is Dashboard, Opportunities, Traders, Activity, Portfolio, Research, Settings. Current opportunities and decision history have separate views. Every screen uses the existing account API rather than creating another financial balance.

## 3. Data collection

New persisted observations include source, receipt and persistence times; connection identity; market/token identity; actual outcome; raw full books; absolute book changes; observed trade prints; sampled bids/asks/depth; derived microstructure; contract and fee observations; frozen decisions and skips; markout labels; specialization snapshots; disabled model artifacts; hypothetical maker observations; and paper alpha order transitions.

Derived features include spread, top bid/ask size, full visible depth aggregates, depth imbalance, observed 60-second buy/sell notional and print count, last print price/size/side/time, price movement, dispersion of recent midpoint changes, window warmup, category, liquidity, market volume, market age, and time to the market end timestamp. An end timestamp is a context feature, not a promise about when settlement will finish.

The immutable observation export taken around 05:12 UTC contains 107,737 tape rows, 5,222 samples, 24 definitions, 1,490 anchors, 10,176 markout rows, 74 specialization snapshots, 861 decisions, 3 model-readiness artifacts, 574 maker observations, and **zero alpha orders**. Markout rows include missing labels; these counts are not counts of successful trades or independent training examples.

`PolyFlow-alpha-observations.jsonl.gz` is 13,299,764 bytes. Its manifest records the uncompressed stream SHA-256 `c07fbcdba621ed1cbd50e4a9333bb43dc7c7389472049379d514ae7c11228b7f`. Later API/research snapshots naturally have different counts because collection continues.

## 4. Market feed

Source: the public Polymarket CLOB market WebSocket. The implementation handles subscription snapshots, absolute `price_change` level updates and `last_trade_price` prints according to the [official market-channel specification](https://docs.polymarket.com/api-reference/wss/market). REST books and contract/fee metadata supplement the stream.

The default target is 20 markets, approximately 40 tokens: owned markets first, recent tracked activity next, then liquidity. This is selected coverage, not the entire venue. Selection examines a bounded liquid-market set, so it is not an exhaustive guarantee that every owned/recent market will be subscribed. The measured initial window spanned 04:27:00–05:12:50 UTC, 25 markets, 50 tokens, and 44 connection identities. The connection count includes development restarts, universe changes, and continuity resets.

Measured source-to-receipt differences in that initial window:

| Event type | Count in latency query | Median | p95 | Maximum |
|---|---:|---:|---:|---:|
| Book snapshots | 1,552 | 1.871904 s | 44.878374 s | 147.831997 s |
| Book changes | 106,554 | 0.037723 s | 0.087109 s | 0.824423 s |
| Trade prints | 257 | 0.041860 s | 0.103638 s | 1.244199 s |

**Snapshot source age includes the age of an unchanged book; it is not pure network latency.** The fast median for changes does not erase stale snapshots or feed interruptions. The UI displays a separate latest-1,000-derived-sample measure and explains this distinction. Receipt-to-storage p95 in the initial API snapshot was approximately 0.138 seconds. Measurements were made during development, not a sustained production load test.

The recorder reconnects with fresh book state after continuity/validation failures, distinguishes print volume from depth updates, uses a bounded queue, and surfaces writer failures. There is no venue-wide sequence-completeness proof. Public wallet signals remain polling-based, with publication and polling delay in addition to market-stream latency. One observed startup wallet-position refresh retained 298 successful snapshots and reported 2 failures; upstream coverage is not silently treated as complete.

## 5. Order book dataset

Ten additive tables were introduced:

| Table | Purpose |
|---|---|
| `alpha_tape` | Hashed event identity, market/token, kind, three timestamps, connection and raw JSON |
| `alpha_samples` | Sample identity, outcome/category, timestamps, bid/ask/midpoint, features and executable-depth evidence |
| `alpha_anchors` | Trader trade, decision or simulated-fill reference, event/known time and frozen inputs |
| `alpha_markouts` | Unique anchor/horizon result, target/known time, observed/missing status and supporting sample |
| `alpha_specialization` | Wallet/category/horizon estimates, as-of time, method version and evidence |
| `alpha_decisions` | Strategy, action, state, edge and frozen decision detail |
| `alpha_models` | Content-addressed JSON artifact, category/horizon, readiness and disabled-by-default state |
| `alpha_paper_orders` | Hypothetical resting-order observations; no cash ownership |
| `alpha_definitions` | Latest official contract/token and fee proof |
| `alpha_orders` | New paper order lifecycle linked to the canonical follower and a unique decision |

Raw tape preserves full snapshots and deltas. Latest derived samples retain the top 20 levels per side plus full-depth aggregates; early development samples retained more levels. Sampling is activity-driven, at most once per second per asset, not fabricated one-second observations when nothing was received.

Minimum order size and its contract observation time are now frozen into new sample books. Earlier samples without that field are retained as market evidence but rejected by executable research replay. Unknown minimum size must not silently become zero. Definitions are latest-state records; frozen decisions and samples are therefore essential. A complete historical contract-definition timeline remains future work.

Indexes support asset/time and market/time queries. SQLite capture uses a consistent read transaction and streaming gzip export. No existing ledger table was replaced. There is no automatic deletion policy; multi-day/high-coverage deployment still needs storage sizing, retention/partitioning and single-recorder ownership. Research export/replay currently targets SQLite.

## 6. Trader intelligence

The historical Quant method is preserved: `realized-nig-v2-loss-aware-unvalidated`. Keep the latest cumulative closed-position revision per condition/token known at evaluation time, aggregate tokens within a condition, and exclude conditions with under $10 observed cost. Raw losses, including losses at or below −100% after fees/rounding, remain in raw metrics.

For condition i, cost Cᵢ, P&L Pᵢ and age dᵢ days:

```
rᵢ = Pᵢ / Cᵢ
xᵢ = clip(log(max(0.000001, 1 + rᵢ)), log(0.1), log(4))
wᵢ = 2^(−dᵢ / 90)
W = Σwᵢ; x̄ = Σwᵢxᵢ / W
κ = 10 + W
μ = W x̄ / κ
α = 3 + W/2
β = 0.25 + 0.5 Σwᵢ(xᵢ − x̄)² + 10W x̄²/(2κ)
SE = sqrt(β / ((α − 1)κ))
L = μ − 1.645 SE
Quant = 100 / (1 + exp(−L / 0.1))
```

The displayed score requires at least 20 distinct conditions and a 30-day observed span. These are research assumptions and a normal approximation to posterior uncertainty, not a calibrated probability of skill. Closed positions do not establish account Sharpe, portfolio drawdown or copy profitability; those unavailable metrics stay null.

Copyability remains separate: at least 20 measured paper execution attempts are required; success means at least 80% of requested dollars filled within the configured limit. The score is 100 times the 95% Wilson lower bound for that conditional success rate. It is neither remaining alpha nor a maker fill probability.

## 7. Category/horizon skill

Two distinct evidence families are stored. Historical closed-return evidence reuses the Quant method per category known now, for enabled tracked wallets. It is stored as horizon `−2`, labeled closed returns, and never backdated into past decisions. Many historical markets still lack authoritative category mapping and remain `unknown`. This task verified that the scheduled job produced 22 such snapshots by 05:15 UTC.

Forward timing evidence groups actual signed markouts by wallet, category and horizon over a 90-day lookback. First average observations within a condition; then let n be the number of condition averages, m their mean, and s their sample standard deviation (0.05 fallback for one condition):

```
weight = n/(n + 20)
posterior = weight × m
SE = sqrt((n s² + 20 × 0.05²)/(n + 20)²)
L = posterior − 1.645 SE
InformationScore = 100 × sigmoid(L/0.01), only if n ≥ 20
```

For smaller samples the score is null, even if the observed mean is large. The method is a zero-centered shrinkage approximation with fixed prior strength; it is not a fully fitted hierarchical Bayesian model. Related conditions can remain dependent. Resolution labels (`−1`) are separate from closed returns and from short-horizon timing labels.

## 8. Information edge

For a reference outcome token, BUY direction is +1 and SELL direction is −1:

```
markout(h) = direction × (midpoint at target horizon − reference price)
touch_markout(h) = direction × (future bid for BUY / ask for SELL − reference price)
```

Horizons are 1, 5, 15, 30, 60, 300, 900, 1,800 and 3,600 seconds, plus official resolution. Trader anchors use the observed trade price; decision anchors use the frozen midpoint as a label reference only. Basket decisions receive separate leg anchors; a basket is not assigned one token's binary payout.

The selected future sample must be received from the target time through a tolerance of `max(0.5, min(5, 0.1h))` seconds, have source time at least target minus 2 seconds, and not have a future source timestamp. If that window was missed, the label is `MISSING_COVERAGE`. There is no nearest-later substitution or interpolation. Features use only information persisted/known by the decision or detection time.

Touch markouts exclude depth and fees and are not net returns. Net-return research instead simulates entry and exit books. Official winner observations alone generate resolution labels. Means, medians, positive frequency, dispersion and a mean/dispersion descriptor are exposed; none substitutes for portfolio performance.

## 9. Smart money consensus

Use tracked events actually detected by decision time. Current flow covers the preceding 60 seconds; independence history is bounded to 7 days and 20,000 events. With an official binary token pairing, buying the opposite token is treated as selling pressure on the reference direction.

For each wallet, net signed trade notional determines one directional vote; repeated fills do not create additional experts. Wallets with fewer than 10 distinct markets of overlap history share a conservative unknown-independence cluster. Other wallets are linked if directional market/token/side Jaccard overlap is at least 0.6 or matching 10-second-bin overlap is at least 0.5. Connected components define clusters.

```
Nw = Σ(direction × observed price × size) over current wallet flow
Iw = 1 / size(wallet's cluster)
Sw = max(0, timing lower estimate), if timing score is available; otherwise 0
Ww = Iw × Sw
pressure = Σ(sign(Nw) × Ww) / ΣWw
```

If the denominator is zero, pressure is unavailable. The audit includes component weights, net observed notional, skilled buyers/sellers, links and unknown independence. Notional magnitude currently sets the net direction but is not an empirically fitted conviction multiplier. Thresholds are fixed research choices, not proof of common wallet ownership or independence. Return correlation, trade-size similarity and richer causal clustering remain unimplemented. Consensus is not a fair probability and has not demonstrated incremental out-of-sample value.

## 10. Markout model

Ten features: midpoint, spread, depth imbalance, recent momentum, short-term volatility, log visible depth, log observed trade volume, buy/sell flow ratio, smart-money consensus, and log time remaining. Models are grouped by category and horizons 5/30/300 seconds. Targets are future midpoint movement; terminal fair probabilities are not inferred from these forecasts.

The trainer compares linear regression, ridge (`alpha=10`), elastic net (`alpha=.001`, `l1_ratio=.5`) and gradient boosting (30 depth-2 trees, seed 7). Restricted momentum-only, imbalance-only and smart-money-only linear baselines share the same execution and split rules. A zero-move baseline is also reported. Missing feature imputation and scaling are fit on training data only.

Training requires 160 distinct conditions per category/horizon, with one example per condition, chronological 60/20/20 partitions, label-known-time purges, and at least 30 observations per partition after purging. Model choice uses validation net **dollars per opportunity** from the observed-size scenarios. Validation overprediction supplies the fixed uncertainty penalty. Final test results do not choose the model. Artifacts remain disabled regardless of the reported result.

The real collection window did not reach these gates. **Train window: unavailable. Validation result: unavailable. Final test performance: unavailable. Enabled models: zero.** The final replay used clean implementation commit `8386843d6bbf9b561ed397bde40c4ae28ceffb0a`: 220,814 tape rows, 10,392 samples, 2,364 decisions and 24,290 markout rows yielded 74 executable scenario labels. After condition grouping, unknown-category cohorts had 1/2/2 conditions at 5/30/300 seconds; Sports cohorts had 3/3/3. These are far below 160. Exclusions were 3,884 missing label/fee cases, 235 missing observed minimum sizes, 267 missing delayed entry books and 26 incomplete roundtrip-depth cases. Exact results are in the delivered research JSON. An early pass found 31 candidate roundtrip labels before the minimum-order-size audit; these must not be represented as validated executable training data. Final replay excludes any sample with unknown minimum size.

Metrics supported when data permits include Pearson/rank IC, directional accuracy, calibration bias, RMSE, net dollars per evaluated opportunity, per-share net outcomes and a descriptive lower bound. Category/price-regime robustness, untouched future confirmation and dependence-adjusted intervals are not yet demonstrated. The model trainer is research scaffolding; insufficient data means no trained result was manufactured.

## 11. Expected net edge

For a supported directional horizon forecast, let `m̂ = current midpoint + predicted movement`. Simulate 10 shares against the observed entry book, respecting finite depth, minimum size, 10% participation, a 10-basis-point adverse price adjustment and a 2% touch-price collar. Insufficient fill depth abstains.

```
gross/share = direction × (m̂ − simulated entry VWAP)
fees/share = simulated entry fees / shares + fee(m̂)
net/share = gross/share − fees/share − assumed exit half-spread
            − 0.002 − model uncertainty penalty
expected dollars = net/share × examined shares
```

Entry spread and entry impact are already in the entry fill; they are not subtracted twice. Exit half-spread is assumed equal to the current half-spread, not predicted by a trained model. The explicit execution buffer is an assumption, not measured adverse selection. Horizon forecasts outside (0,1), unavailable models or unavailable fees abstain. SELL is a research direction, not permission to short an unowned token.

The reused fee schedule computes `rate × [p(1−p)]^exponent` per share from observed market metadata; it does not assume a universal zero fee. See the [official fee documentation](https://docs.polymarket.com/trading/fees). Current live-calibrated slippage, adverse-selection and fill-probability adjustments are unavailable.

## 12. Arbitrage engine

Implemented: buy both complementary tokens of one officially identified, active, open, accepting-orders binary condition. Token identities and condition identity must match official contract evidence. Contract/fee proof must be at most 300 seconds old; source books must precede execution and be at most 10 seconds old.

For equal quantity q on both legs:

```
theoretical/share = 1 − ask₁ − ask₂
cost(q) = Σ(observed-depth notional + observed fees), with 10bps adverse prices
buffer(q) = 2 × 0.002 × q
profit(q) = q − cost(q) − buffer(q)
return on deployed capital = profit(q) / cost(q)
```

Search considers the minimum permitted quantity, joint depth breakpoints and a budget-limited touch candidate. Both legs must fill the same quantity within the common budget and participation constraint. Choose the examined quantity with highest net dollars. This is a bounded search, not a proof that every possible depth-dependent optimal quantity was enumerated. The paper execution threshold is greater than $0.01 net estimated profit.

The contractual complete-set payout follows [Polymarket position mechanics](https://docs.polymarket.com/trading/positions/how-positions-work). Negative-risk conversions are conservatively rejected. Cross-market implications, exhaustive multi-market baskets, negative-risk conversion strategies, fuzzy semantic relationships, and selling unowned complete sets are not implemented. There is no exchange-level atomicity guarantee; the paper provider's two-leg atomicity is a database simulation property. Settlement/merge timing, capital lockup and live leg risk prevent treating the arithmetic as risk-free realized income.

## 13. Fill model

**UNTRAINED.** The system records hypothetical best-bid BUY orders, visible size ahead, size, placement/expiry, features, connection, and subsequent public trade evidence. They are separate from account orders and do not debit cash.

Only opposite-aggressor prints at the exact limit and strictly after placement consume assumed queue. Cancellations do not advance it; touches do not establish fills. Partial quantities are supported. A continuous observed sample window with gaps no larger than 5 seconds and one connection is required; otherwise the result is `UNKNOWN_COVERAGE`. Public print completeness and hidden liquidity remain unknown even when this gate passes.

Targets can describe fills within 1/5/30 seconds. The training helper compares logistic regression with a constant-rate baseline after at least 300 covered observations across 50 markets in one domain and adequate purged chronological holdouts. Brier score, log loss and reliability bins are supported. Simulated and reconciled-live examples cannot be mixed into a purported live-calibrated model. No fitted model or live calibration exists; final row assembly and broader execution baselines still require work.

## 14. Slippage model

Operational paper cost uses level-by-level observed depth, limited participation, minimum order size and an explicit adverse price buffer. It is deterministic simulation, not learned slippage.

A ridge-versus-constant training contract exists for genuinely delayed recorded-book or reconciled execution targets. It requires one consistent source domain, known-before-order features, future outcome knowledge, at least 160 distinct markets and purged time splits. Same-book simulated self-comparisons do not demonstrate prediction accuracy. There is no trained slippage artifact, continuous empirical recalibration service or live error distribution.

## 15. Adverse selection

**UNTRAINED.** Conditional post-fill signed markouts can be attached to simulated maker fills, using the same horizon/coverage rules. The training contract compares ridge with a constant baseline on timestamp-valid observations. No stable conditional fill dataset or validated adverse-selection model exists yet.

Missing post-fill labels stay missing. The fixed $0.002-per-share risk buffer in candidate economics is not renamed a learned adverse-selection estimate. Hidden liquidity, incomplete print streams and the absence of live order acknowledgments materially limit inference.

## 16. Maker versus taker

The comparison helper selects the greatest supported positive expected dollar value among TAKER, MAKER and WAIT, otherwise SKIP. An unavailable maker fill/adverse-selection estimate remains null; it does not become costless execution.

The deployed router records directional candidates as WAIT/SKIP because there is no enabled validated forecast with a fully implemented directional exit policy. It may send positive verified complete sets to the paper provider when unpaused. Maker activity is observational only. Inventory-aware two-sided quoting, fixed-offset comparisons, cancellation/repricing optimization and live maker/taker choice are not operational.

## 17. Opportunity router

The bounded cycle runs every 30 seconds. It selects latest samples persisted before evaluation starts, generates smart-money directional candidates and verified binary complete-set candidates, freezes inputs/model references/costs/reasons, and records every evaluated WAIT or SKIP.

Ranking is descending estimated net dollars at the examined size. Missing economics rank after supported values. Current UI candidates use the same dollar criterion, while history is chronological. Different capital-lockup horizons are not yet optimized through a common time-adjusted utility; identical dollar EVs can have different capital efficiency.

Decision detail includes evaluation start, features-known cutoff, ready time, calculation duration, sample references, model versions, forecast, smart flow, bid/ask/spread, available capacity, missing model fields, risk state and reason. The ready timestamp includes computation delay. Earlier development records predate some timestamp/minimum-size hardening and remain identifiable in the retained development capture; they are not an untouched prospective validation period.

Frozen model artifacts use content hashes, category/horizon, features, normalization, hyperparameters, windows and available evaluation metadata. Inference rejects disabled, unvalidated, future or out-of-range artifacts. Feature distribution drift has a descriptive PSI helper; automatic retraining/promotion is not enabled. Full decision reproducibility still depends on retaining the matching code/configuration and all supporting observations, not just a semantic version string.

## 18. Position sizing

The paper provider reuses the existing common budget. Let base be the lesser of conservative marked equity and cash plus observed position cost. Equity supplied to this calculation is capped at initial capital. With confidence c, budget is the nonnegative minimum of:

```
cash
maximum trade dollars
base × trade fraction × c
remaining trader/strategy bucket allowance
remaining condition allowance
remaining category allowance
remaining total exposure allowance
```

The complete-set provider uses c=1 for arithmetic sizing, then requires proof, executable depth, both legs and positive buffered dollars. This does not mean certainty of live profit. Both legs together share one trade budget. Existing exposure counts include stopped configurations and overlapping wallet lots; unknown categories share one bucket. An additional retained open-cost bound is explained below.

Research-only uncertainty-adjusted fractional Kelly is:

```
p_lower = max(0, p − uncertainty)
f = fraction × max(0, (p_lower − all_in_cost)/(1 − all_in_cost))
```

This assumes a binary terminal payoff, all-in cost strictly between 0 and 1, and a credible terminal probability. Default fraction is 0.1 and permitted fraction is at most 0.5. Horizon markout forecasts are not fed in as terminal probabilities. The helper does not size the running account. Strategy allocation optimization, covariance-aware Kelly and empirical sizing comparisons remain research work.

## 19. Risk limits

Important code defaults are listed below; the actual persisted account policy remains authoritative.

| Control | Default / behavior |
|---|---|
| Global and account pause | Paused until explicitly released; existing pause retained |
| Live provider | Unavailable; no automatic activation |
| Single trade | $25, including both complete-set legs |
| Base trade fraction | 1% |
| Trader/strategy bucket | 10% |
| Condition exposure | 5% |
| Category exposure | 20%; unknown categories pooled |
| Total exposure | 50% |
| Daily loss | 2% of initial capital |
| Drawdown | 10% |
| Maximum signal age | 60 seconds |
| Quote freshness | 10 seconds; future quotes rejected |
| Spread | 0.03 price points |
| Slippage collar | 2% relative to touch |
| Depth participation | 10% |
| Extra simulator price buffer | 10 bps |
| Alpha open-order cap | 20; unresolved UNKNOWN blocks new alpha execution |
| Minimum alpha profit | Greater than $0.01 after modeled costs/buffers |
| Disabled markets | Configurable list |

Legacy policy also contains minimum skill/Copyability, trader drawdown, overlap threshold and correlated exposure fields. Those legacy wallet-selection fields are not all applicable to deterministic baskets; a new comprehensive cross-strategy covariance/event-payoff risk optimizer is **not implemented**. Alpha entries share the ledger, category/condition/strategy/total caps and portfolio checks, but do not claim all legacy overlap controls became universal correlation protection.

The provider rejects unreconciled or unvalued portfolio state, stale opportunities/books, unavailable definitions/fees and reused source-book evidence. Financial changes share the existing lock/transaction. Both paper legs commit together or neither does; duplicate decision submission returns the existing order. UNKNOWN has no retry transition. An operational live UNKNOWN reconciler still does not exist.

The existing daily-risk setting also limits all open cost to that fraction of initial capital. At 2%, this can cap exposure at $200 on $10,000 even with no daily loss. This conservative conflation was preserved rather than silently increasing risk. Separating daily realized/marked loss from total stressed loss is a required next risk change, followed by measured sizing experiments.

## 20. Strategy backtest

| Strategy | Current result |
|---|---|
| A — Pure historical copy | Existing replay retained; complete contemporaneous portfolio coverage insufficient |
| B — Smart-money filtered copy | Signal infrastructure exists; no completed strategy portfolio backtest |
| C — Smart-money markout | Chronological model/scenario harness; training evidence insufficient |
| D — Relative value/arbitrage | Binary complete-set scanner and paper provider; no portfolio performance sample |
| E — Fair-value directional | Provider interfaces only; external models absent |
| F — Market making | Queue observations only; no complete maker strategy backtest |
| G — Combined router | Common decision/ledger path; no validated combined portfolio result |

For all seven, gross/net return, volatility, drawdown, Sharpe-like and Sortino-like ratios, turnover, fees, slippage, utilization, trade count, edge, worst period, capacity and log growth remain unavailable as strategy results. The JSON deliberately contains nulls. This is **not** a claim that all seven complete portfolio backtest engines have been implemented and run.

The alpha scenario replay uses decision-ready time plus one second, a book persisted by that execution time, source/receipt freshness, finite depth, known minimum size, observed fees, 10% participation and a 10bps adverse price adjustment. It starts with a $10 maximum BUY scenario and requires a complete sale of the simulated acquired quantity; a partial entry can yield a smaller scenario. Exit prices come from observed bids, not midpoints. The entry fee schedule is held constant over the horizon, an explicit limitation.

These overlapping opportunity scenarios do not reserve concurrent portfolio capital and cannot be added into a portfolio equity curve. Performance attribution and capacity scaling still require full strategy-specific execution and inventory replay. Model selection/validation choices can overfit; final test inspection cannot be used to tune an impressive curve. This concern is consistent with the [backtest-overfitting literature](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf).

## 21. Small-capital results

| Starting capital | Validated return / preferred strategy |
|---:|---|
| $500 | Insufficient complete portfolio coverage |
| $1,000 | Insufficient complete portfolio coverage |
| $2,500 | Insufficient complete portfolio coverage |
| $5,000 | Insufficient complete portfolio coverage |
| $10,000 | Insufficient complete portfolio coverage |

There is no evidence yet that smaller capital increases net returns. Minimum order size, fees, depth, shared budgets, capital lockup and the retained open-cost limit are material. The deterministic scanner examines bounded quantities rather than linearly multiplying one fill. A true multi-size portfolio comparison has not been completed. No return percentages or capacity advantage were invented.

## 22. Risk-of-ruin analysis

Current 10%, 20%, 30% drawdown and major-impairment probabilities are **unavailable**. The bootstrap helper requires at least 90 complete, consecutive, reconciled portfolio-day returns including open marks, fees, cash and exposure. Closed-position returns or a few trade scenarios cannot masquerade as daily equity.

When valid inputs exist, the helper samples 7-day moving blocks, 2,000 paths of 180 days, seed 17, and reports drawdown exceedance rates, median maximum drawdown, p95 losing streak and log growth. These are conditional on observed regimes and cannot quantify unseen catastrophic tails. No such 90-day input series exists for this new engine, so no bootstrap result was produced. Comparing sizing approaches still requires distinct valid portfolio paths.

## 23. Walk-forward results

No eligible cohort supports walk-forward results. The implementation freezes the selected model family/hyperparameters at the validation boundary; later folds refit only on outcomes known before the next fold, using 30-condition steps and fresh training normalization. Fold metrics are separate from training metrics.

This supports model/scenario walk-forward research, not a completed end-to-end capital-constrained strategy simulation. The short development collection window was used to debug data quality and therefore must not serve as an untouched final profitability test. A new prospective window with frozen rules is required.

## 24. Paper trading results

At the verified initial checkpoint, the preserved account `primary-paper` had starting capital $10,000, cash $9,875, marked equity $9,990.51, total P&L **−$9.49**, realized P&L $0, and previously paid fees approximately $3.3428. Five prior paper BUY fills produced one aggregated Liverpool No position at $125 cost. The portfolio reconciled.

There were **zero new alpha account orders/fills**. Global pause remained enabled. Hypothetical maker observations are not financial fills and are not included as paper trading profits. Atomic two-leg execution, cash accounting and duplicate submission were verified with explicitly labeled engineering fixtures in an isolated test database; that is software verification, not market evidence. Latest account state is supplied separately because valuation can change.

## 25. Profitability evidence

**INSUFFICIENT EVIDENCE.** No enabled validated forecast, independent out-of-sample economic result, complete alpha portfolio history or calibrated maker execution sample exists. A deterministic candidate, a large raw event count, a high historical Quant Score or positive average markout does not demonstrate follower profits after costs.

The implementation now collects evidence needed to answer the research question. It has not answered it positively. It also has not established that every strategy is unprofitable; the available data cannot support that conclusion either.

## 26. Model limitations

Major limitations are the selected universe and short runtime; interruptions and activity-driven sampling; old initial snapshots; incomplete public print identity/coverage; missing historical minimum sizes; unknown historical categories; correlated conditions and news shocks; survivor-selected wallet history; fixed unvalidated prior/overlap thresholds; sparse independent timing observations; and no external terminal fair-value model.

Execution limitations include simulated queue priority, hidden liquidity, unchanged-horizon fee assumptions, fixed spread/buffer assumptions, top-20-level derived depth, no live acknowledgments or fill reconciliation, and no operational directional exit or maker quoting policy. Identical public prints without distinct sequence identity may be deduplicated together. Definition changes are not fully historized. Early development evidence predates final hardening; minimum-size exclusions prevent treating it as fully executable.

Model evaluation does not yet provide dependence/multiple-testing-adjusted confidence, robust price-range/category/regime analysis, strategy attribution, covariance optimization or complete capital-constrained A–G simulations. Test-suite success establishes specific engineering behavior, not financial safety or profitability under every market condition.

## 27. Data still needed

Highest priority: sustained source/receipt/storage-valid books and prints across more independent resolved and active conditions; reliable minimum-size/tick/fee/status histories; frozen smart-flow predictions with covered future targets; matched entry/exit depth; and complete daily reconciled portfolio equity.

Execution research also needs more queue observations with verified coverage, simulated-fill markouts, eventual reconciled order acknowledgments/cancellations/partial fills, prediction-to-fill slippage residuals, and latency measured through actual submission. Live data would require a separately engineered, explicitly enabled live provider; this build does not provide one.

External provider interfaces currently return unavailable for sports, crypto, politics and economics. Sports odds/game state, crypto spot/volatility/settlement context, polling or economic releases require timestamped licensed/access-supported sources before category fair-value training is credible. Nothing is filled with invented odds or probabilities.

## 28. Files changed

New implementation files:

- `app/alpha/feed.py`, `markouts.py`, `intelligence.py`, `models.py`, `edge.py`, `orders.py`, `router.py`, `execution.py`, `providers.py`, `jobs.py`, and package initialization.
- `app/db/alpha.py` and migration `alembic/versions/f834277765c1_add_persistent_alpha_tape_markouts_.py`.
- `app/api/routes/alpha.py` and `app/web/static/alpha.js`.
- `research/alpha.py`, `register_alpha.py`, `execution_models.py`, `portfolio_risk.py`, `archive_alpha.py` and the compact real-data evaluation JSON.
- `tests/test_alpha.py`, `tests/test_alpha_research.py`.
- `docs/ALPHA_STARTING_AUDIT.md` and this report.

Integration/configuration changes: `app/config.py`, `app/db/models.py`, `app/main.py`, `app/worker/scheduler.py`, `app/copying/worker.py`, `app/web/static/app.js`, `app/web/static/index.html`, `run.sh`, `.env.example`, `.gitignore`, and `README.md`.

The source archive and patch contain the implementation. Large observations, database backups, raw research captures and local credentials are not source-code commits. The existing unpushed copy foundation is included in the patch from the repository's observed remote main.

## 29. Tests

Final validation is recorded in the accompanying test log. The completed suite has **140 passing Python tests and one skipped optional PostgreSQL integration test**, plus **3 passing frontend API tests**. Ruff lint/format checks, JavaScript syntax checks and `git diff --check` pass. SQLite Alembic upgrade, schema check, downgrade and re-upgrade were verified on an isolated migration database; the actual account was not downgraded or reset.

New checks cover source timestamp retention, event deduplication, absolute deltas, invalid/crossed/future/mismatched data, initial-snapshot requirements, out-of-order resets, grouping split fills, sparse-score abstention, unknown-independence discounting, proof/depth/fee-aware complete sets, deep-book small budgets, queue touches/partials/timing, UNKNOWN retry rejection, unavailable-model abstention, Kelly input bounds, API authorization, missing markout windows, atomic canonical two-leg accounting, idempotence, portable inference/time gates, category/horizon artifact identity, synthetic-source rejection, current dollar ranking, stale maker evidence rejection and actual-dollar research utility.

Chrome checks exercised all seven navigation views, a trader's history/category evidence, the tracking/configuration form without saving, opportunity decision audit, research readiness, current/history switching and the reconciled portfolio. The final browser check found no warning/error entries. Mobile/responsive behavior, PostgreSQL runtime, long-duration throughput and live exchange order behavior were not verified.

## 30. Production readiness

| Component | Classification and practical limit |
|---|---|
| Selected public recorder | DATA COLLECTION READY for monitored local use; continuity/storage scale still need soak testing |
| Trader/history/ledger UI | PAPER READY within existing single-operator scope; upstream coverage remains partial |
| Markouts and decision journal | DATA COLLECTION READY; explicit missing coverage, development-window caveats |
| Category/horizon and consensus | RESEARCH ONLY; unvalidated scores and sparse evidence |
| Markout training/replay | RESEARCH ONLY; executable-scenario harness exists, no trained model or full strategy backtest |
| Binary complete-set arithmetic | RESEARCH ONLY scanner; restricted deterministic contract types |
| Complete-set execution provider | PAPER READY for the guarded supported basket; no real alpha fills yet |
| Maker queue observation | DATA COLLECTION READY, simulated only |
| Fill/slippage/adverse models | RESEARCH ONLY / UNTRAINED; assembly, data and calibration incomplete |
| Kelly, ruin and allocation | RESEARCH ONLY; no empirical sizing/ruin result |
| Category external fair value | RESEARCH ONLY interfaces; no active external providers |
| Live execution | Neither LIMITED LIVE READY nor LIVE READY |

P0 is substantially implemented for selected local collection and paper measurement, but not certified as complete production infrastructure. P1 has research estimates, model contracts, cost calculations and a restricted arbitrage router. P2 has conservative observation/training scaffolding, not a deployed execution optimizer. P3 reuses risk and adds research equations/helpers, not validated allocation. P4 provides extension interfaces only.

Security preserves authenticated mutations, loopback/same-origin local access, in-memory frontend operator tokens and disabled normal-mode legacy synthetic execution routes. Portable JSON models avoid untrusted pickle loading. No private trading key is needed for collection/paper mode; no credentials were added to the source archive. This remains a single-operator application, not a multi-tenant production trading service.

## 31. Next five highest-value experiments

The ranking below reflects expected information value for improving eventual net returns; it is not a measured return forecast.

1. **Freeze the current rules and collect an untouched execution dataset.** Measure coverage, source age, receipt/storage lag, minimum-size availability and independent-condition counts; target enough distinct conditions for purged cohorts. Stop trying to fit around missing books. This is the prerequisite for every reliable profit comparison.
2. **Measure trader timing after real detection delay.** Compare simple mean markout, shrunk category/horizon evidence and independence-adjusted consensus against momentum/imbalance, with the same delay, executable-depth costs and untouched dates. Test whether smart money adds incremental net dollars rather than merely identifying already expensive tokens.
3. **Run a complete-set capacity and capital-lockup experiment.** Record every verified candidate and cost/depth rejection; compare $500–$10,000 risk-limited budgets with coupled legs, minimum quantities and settlement time. Extend contract types only after deterministic payoff proof. Determine whether small positive arithmetic survives costs and realistic leg timing.
4. **Compare conservative maker observations with delayed taker scenarios.** Use covered queues, exact-side prints, fill fractions and post-fill markouts; compare best bid/ask and fixed offsets before training complexity. Evaluate missed fills, adverse selection and net dollars together. A calibrated simulated model still needs separate live validation later.
5. **Separate daily loss from total stressed exposure, then compare sizing prospectively.** Implement common event/strategy risk groups and a complete shared-capital replay. Compare fixed risk with 0.1/0.25 Kelly only where calibrated terminal probabilities exist; measure log growth, concentration and drawdown at each account size. Do not relax the current bound based on a few favorable trades.

Run the existing checkout with `bash run.sh`, then open `http://127.0.0.1:8000/`. Keep the process running for collection. The existing account remains globally paused; research observations continue without turning them into financial fills. The delivery note contains exact local paths, source revision, verification files and GitHub publication status.
