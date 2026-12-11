# NBA availability challenger v1 — frozen before fitting, 2026-12-02

This is an observational availability model, not a causal estimate of an injury's effect.
The 2026–27 outcomes were already inspected for the team-form model. All results on
that season are exploratory, including paired comparisons. Only subsequently captured
forecasts and executable prices can provide new forward evidence.

## Data and timing

Use the public NBA-derived archive documented at
https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md and published at
https://basketball-data.billmill.org/nba/. Capture SHA-256 receipts for the 2025, 2026
and 2027 season partitions. Verify an archived report against an original NBA PDF.
These are retrospectively downloaded data: publication timestamps are not proof of
our having received the data at the time, and upstream revisions remain possible.

Match NBA games to the existing ESPN cohort by Eastern game date, explicit franchise
ID crosswalk, home/away order and tipoff within 60 seconds; require matching final
scores. Exclude unmatched games rather than fuzzily joining them. Keep the baseline
team features and its 48-hour result-availability assumption unchanged.

For each game use the last single injury-report snapshot published at or before
tipoff minus 30 minutes, no more than six hours old. Both teams must have rows in
that exact snapshot. Missing rows do not mean healthy: the archive omits teams that
have not submitted, teams with no listed players, and some unmatched player names.
Report exclusions and this selection bias. Do not backfill a missing team from an
older snapshot or use a report published after the cutoff.

For each reported player, estimate role using at most the last ten regular-season
appearances within the preceding 365 days, whose tipoff plus 48 hours is at or before
the prediction cutoff. Use prior minutes and points only. Do not use that game's
participation/starter flag, end-of-season totals, or a present-day roster as a
historical feature. Cross-team player history is allowed; role changes are a limitation.

Append six home-minus-away features to the three team-form features: total prior
minutes for Out, Doubtful, Questionable and Probable players (each divided by 240),
total prior points for Out players (divided by 100), and count of non-Available
listed players lacking prior appearances (divided by 10). Include all reported
absence reasons, including rest and G League; call these availability features,
not injury diagnoses. Unknown players contribute an explicit unknown count.

## Fixed experiment

Fit standardized logistic regression separately for a matched-cohort team-only
baseline and the availability challenger. Train on 2024–25; select C from 0.1, 1,
10 using 2025–26 games strictly before 2026-01-31 UTC. Refit each on all eligible
2024–26 games. Evaluate once on the already-viewed 302-game 2026–27 cohort, restricted
to eligible matched games. Report sample coverage, log loss, Brier score, accuracy,
paired log-loss improvement and a 2,000-replicate UTC-date block bootstrap interval
(seed 7). Do not change features or thresholds in response to that result. Export
the model even if it fails; keep it research-only, with no automatic promotion.

## Live collection and execution costs

RotoWire's public NBA lineup page distinguishes expected from confirmed starters.
Only explicit `Confirmed Lineup`, five unique named starters, an exact date/team/time
match, retrieval within five minutes, and observation before tipoff may be labeled
provider-confirmed. Record first observation of each distinct confirmed set and its
source hash; later changes revoke the previous set. Expected or postgame flags never
establish pregame confirmation. Conflicts with a fresh official Out report block use.
No historical lineup model is trained until timestamped pregame evidence exists.

Live injury inference requires both fresh, submitted official NBA team reports,
unique name-to-player mappings, and role data generated within 36 hours. Compute
role histories with the same cutoff as training; unknown names or stale inputs
produce an unavailable challenger, not a zero adjustment. Keep baseline and challenger
forecasts distinguishable. If complete, evaluate both against the same real CLOB
books, per-market fees, 10 bps slippage, minimum size and depth restrictions.

Freeze the challenger separately by model ID in the existing 15–30 minute pregame
window, using only injury reports published by tipoff minus 30 minutes. Do not replace
older forecasts. All prior NBA edge protocol selection, price, settlement and manual
promotion rules still apply. Keep no-bet games and unavailable-input counts visible.
The research $10 comparisons do not open account positions or place real orders.
