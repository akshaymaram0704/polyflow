# Market and confirmed-lineup NBA experiment

Declared December 10, 2026 Chicago time, before collecting the next NBA slate.
This is a separate experiment, activated for game dates December 11 onward.
Existing team and availability model IDs, coefficients, 15–30 minute capture
windows, $20 entries and recorded results remain unchanged.

## Cold start and data capture

The new pipeline begins in **COLLECTING TRAINING DATA** state. Its probability
is explicitly the contemporaneous normalized paired-book midpoint, a market-only
control. It never selects a bet while unfitted. This is not a trained market
model or a profitability claim. Old snapshots without confirmed starting pairs
cannot be relabeled as observations for this protocol.

Freeze the first valid observation 5–15 minutes before tipoff, once per game and
model ID. Require both provider-confirmed starting fives, observed pregame with
lineup evidence no older than two minutes; official NBA reports must be complete,
published before the forecast and at most 30 minutes old. Use the same official
report for injury features and lineup-conflict checks. Quotes must be paired,
fresh within ten seconds, and match the canonical full-game moneyline and rules.
Missing data remains visibly missed; a valid untrained snapshot is a no-bet.
No hindsight paper entries, inferred final-price labels, or changed old results.

Player identities use exact normalized names and verified aliases, never fuzzy
matching. Require ten distinct starter IDs, prior role history for every starter,
and matching last verified team. Retain unknown-role counts for reported injured
players without prior appearances. Known team conflicts and starter/Out conflicts
reject the observation. A recent trade without verified team history is unknown,
not a confident reassignment. Confirmation does not rule out later scratches.

Roles use up to ten preceding appearances within 365 days, conservatively
available after tipoff +48h. This lag is a limitation, not real-time player stats.
Save IDs, role summaries, source hashes/timestamps and the exact feature vector.
Existing source adapters continue updating; do not add paid data subscriptions.

## Predeclared model

Predict home win including overtime. Use market logit as an offset with fixed
coefficient one. Fit a regularized residual logistic correction from:

1. Team-model logit minus contemporaneous market logit.
2. Home-minus-away Out, Doubtful, Questionable and Probable prior minutes /240.
3. Out players' prior points /100 and unknown-role count /10.
4. Confirmed starters' prior minutes /240 and points /100.
5. Starter last-five versus last-ten minutes change /240.
6. Out players' prior minutes /240 weighted by exp(−days since last game /14).

The last feature distinguishes recent from longstanding absences; it is a
predeclared proxy, not an assumed causal injury penalty. Prior minutes/scoring
and replacement starter composition are not established player-impact ratings.
No hardcoded star-player boosts or assumed outcomes for questionable players.

Train only after at least 200 unique officially resolved confirmed observations
on 30 NBA dates. Use the last ten dates as chronological development validation;
require at least 140 earlier training games, both outcome classes, and at least
40 validation games. Training labels must have been officially observed before
the first validation forecast. Fit standardization on training only. Fix L2=10
on the summed logistic loss, including the intercept; use L-BFGS-B. Do not tune
weights, thresholds or hyperparameters using the already-viewed paper outcomes.

Compare log loss and Brier against market-only on identical validation games.
If either is not improved, report rejection and produce no candidate artifact.
If both improve, freeze the same trained parameters for a separately identified
future paper test. No automatic activation, refit, overwrite or live promotion.
Development validation is not an untouched future test or evidence of profits.

After a fitted candidate is explicitly activated, use the existing $20 inclusive
of fees paper fill rules, observed per-market fees, 10% depth participation,
10 bps slippage, 3-cent maximum spread, 12–65 cent prices and minimum 3-point
conditional margin above break-even. The margin is not a confidence bound.
Track a separate alternative $300 bankroll and keep pending funds committed.
Do not pool this journal with either older model or the user account portfolio.

## Review before money

Require a new prospective record under the fitted, frozen version: sufficient
selected bets, at least 200 resolved forecasts across 30 dates, calibration
review, better proper scores than the market and positive lower uncertainty
bound for after-cost profit. Date blocks do not remove team dependence. Review
execution stress, missing-input coverage, and dollar exposure separately. No
sample threshold alone guarantees profitability. Live orders remain disabled.

Train on the research machine, never the small Azure collector:

```sh
python -m research.nba_market JOURNAL.json --out NEW_EXPERIMENT_DIRECTORY
```

The command always records readiness/evaluation. It emits no fitted model if
coverage or validation fails. A resulting candidate has no activation date;
it cannot silently replace the collecting control. Model identity covers the
artifact, features, protocol hash, parameters and source-journal hash.

The collector and dashboard expose the new cohort, readiness counts, explicit
missing-input reasons, and its separate capture window. Training snapshots have
no investment return; they must never be advertised as profitable trades.
