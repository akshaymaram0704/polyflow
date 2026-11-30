# PolyFlow overnight evaluation protocol — 2026-11-30

This protocol is fixed before inspecting new predictive holdout results. Start:
local commit `f7e0314d335125ad6a6eb9d65480356d0ee86013`; GitHub main is
`fb77e852ec88dbbbe16951a170085de1aab18bd0`. The current app is newer than GitHub.
All work is isolated on `codex/overnight-ranking-2026-11-30`. Main, deployments,
existing paper balances and live execution are not changed.

## Prediction and primary comparison

The current discovery ranker is `realized-nig-v2-loss-aware-unvalidated`, defined
in `app/scoring/skill.py`. It ranks conservative historical realized-opportunity
evidence, not validated expected follower returns. The older open-position
composite in `app/scoring/ranking.py` is a separate compatibility system.

At scoring time T, features use only observations whose event_at AND known_at
are at or before T. The prediction target is the equal-market mean bounded log
opportunity return of NEW market positions closed during (T,T+90 days], as
actually known by the end of that window. Use a 180-day feature lookback.
Exclude revisions of previously seen assets and all markets already in feature
history from the forward label. Report exclusions and censoring. This measures
closed opportunities, not portfolio or copy-execution returns.

Primary metric: mean **NDCG@40** over chronological scoring cohorts. K=40 is the
actual default first-page size of `/product/discover` and the Traders UI. Never
silently replace K with cohort size: fewer than 40 scored/labelled traders makes
that cohort unavailable for the primary metric. Use nonnegative bounded gain
`exp(clipped_log_return)`, discounted by log2(rank+1). Secondary metrics:
Spearman rank correlation, top-40 mean target, fraction positive, and coverage.
The legacy recommendation engine's configured top-300 is reported separately
where reconstructable; it is not silently treated as the modern discovery ranker.

Require at least five nonoverlapping fully matured cohorts. The newest cohort
is a final holdout, never used for model selection or preprocessing. Validation
uses expanding earlier training cohorts and purges labels whose end is at or
after the validation feature date. Record shared feature/label markets across
folds; run a market-disjoint sensitivity check where coverage permits.
Repeated traders are expected for this known-trader product and reported;
market overlap is not disguised as unseen-market generalization.

Candidates, frozen before tuning: current NIG lower-bound ranker; simple trailing
ROI; NIG recency half-lives of 30 and 180 days; regularized Ridge with alpha in
{1,10,100}. A small depth-limited tree may be evaluated only with >=500 training
rows and >=50 independent markets. Preprocessing fits only training data.
Seed sensitivity uses {7,19,43} where an estimator is stochastic; no redundant
seeds for deterministic Ridge. Failures are recorded and other trials continue.

Meaningful improvement requires >=0.02 absolute NDCG@40 above BOTH the current
ranker and simple baseline on the frozen holdout, a positive lower 95% bound
under resampling independent market/time groups when enough groups exist, no
material top-40 target deterioration, adequate activity-stratum coverage, and
all app checks passing. Insufficient uncertainty estimates block promotion.
Freeze the selected validation candidate and parameters to a hashed artifact
before touching holdout labels. The existing ranker remains active unless every
gate passes; research code must not write production model pointers.

Report results by cohort and prior-market activity (20–49, 50–199, >=200 markets),
with feature construction, batch-scoring latency and per-trader inference cost.
No simulated return is claimed without recorded contemporaneous fees, bid/ask
depth, executable sizes and latency constraints. Public closed-position PnL is
not a substitute for a follower ledger.

## Data availability and pilot interpretation

Data API v1 retired on 2026-11-02 (verified HTTP 410). Public v2 trades return
real rows with cursor pagination and snake_case fields. Preserve actual
collection time as known_at; never backdate current cumulative positions.
Record request URLs/parameters, timestamps, bounded retries, raw response hashes,
normalization exclusions, duplicate counts, coverage and dataset fingerprints.
Current-activity wallet selection is survivor-biased and must be disclosed.

The remote **operational** pilot fits Ridge to current descriptive trader
features and saves portable parameters plus the real-data training matrix. It
reconstructs current evidence; it is NOT a predictive ranking benchmark or an
investment result. A fresh job verifies all checkpoint hashes and reproduces
saved predictions. App smoke tests use clearly labelled fixtures. The full
predictive comparison remains incomplete if strict historical cohorts do not
exist. More CPU or an eight-hour wait cannot create 90-day labels.

## Execution boundaries

Use the existing public repository's standard GitHub-hosted `ubuntu-latest`
runner. No GPU, paid larger runner, local Docker, VPN, user secrets or localhost
service is required remotely. Checkpoints are GitHub Actions artifacts, outside
the runner, with explicit retention. A successful pilot must transfer state to
a new hosted job before launching the full run. Full work is bounded to about
eight hours overall and split into jobs comfortably below the six-hour job
limit. A workflow file or queued job is never a power-off readiness proof.

Local baseline: 152 pytest passes, one skipped PostgreSQL integration test;
Ruff lint and format passed; three Node API-contract tests passed. The local
Docker daemon is unavailable. Live v1 API failure is pre-existing. Subsequent
results must identify their tested SHA and distinguish fixtures from real data.
