# NBA current-season and forward market protocol — 2026-12-02

Frozen before examining current-season model performance. The earlier corrected
2025–26 baseline holdout was already viewed and is exploratory, not reused as a
new independent test.

## Outcome model

Use completed, non-neutral regular-season games between the 30 NBA franchises.
Predict home winner including overtime. Historical result availability is
assumed to be tipoff + 48 hours; this is not a point-in-time availability dataset.
Do not use current standings, closing odds, today's rosters or retrospective
starter flags as historical features.

Compare fixed Elo (K=10, home=50) with regularized logistic regression using
season-regressed Elo difference, last-10-game scoring margin difference, and
rest difference (capped at seven days). Regress ratings 33% toward 1500 and clear
rolling margins at each October season boundary. Train candidates on 2024–25;
choose C from 0.1, 1, 10 on October 2025 through January 30, 2026 by log loss.
Refit on all 2024–26 games. Freeze parameters and code hashes before evaluating
October–December 1, 2026 results. Do not change hyperparameters after viewing
this test. Report Brier, log loss, calibration, and date-block paired uncertainty
against fixed Elo and a training home-rate baseline. A worse challenger stays
research-only. Beating a naive baseline is insufficient for promotion.

## Live inputs and market comparison

Persist received timestamps, source URLs, response hashes and raw public data.
Current injuries/lineups are context, NOT learned probability adjustments:
there is no historical point-in-time player availability/impact dataset yet.
Missing reports are unknown, not healthy. Projected starters are not confirmed.
Preserve conflicting statuses. Fail closed on unavailable or stale sources.
Never label previously retrieved news as newly reported.

Match ESPN game date in America/New_York, explicit franchise aliases, home/away
and tipoff against the official Gamma event. Use only its exact canonical
full-game two-outcome moneyline, with matching team outcomes and CLOB tokens.
Preserve rules and their hash, including cancellation/50–50 provisions.

Compare BOTH outcomes with official CLOB buy depth and per-market fees.
Simulate $10 taker budget, 10% depth participation, 10 bps adverse slippage,
max 3-cent spread, at least 95% budget fill. Break-even probability is total
cost including fees divided by shares. Conditional expected profit is
model probability × shares minus total cost; this is not an established edge.
No rebates, exit fills or guaranteed liquidity assumed. Candidates must cost
12–65 cents and exceed break-even by 3 percentage points. This is a research
buffer, not a confidence interval.

## Forward evidence and promotion

Archive comparisons. Freeze the first valid observation in the 15–30 minute
pregame window per game/model version. Choose at most one side by highest
conditional expected profit among qualifying outcomes; record no-bet games too.
Never overwrite frozen forecasts after outcomes, schedule changes or news.
Only official resolved CLOB payouts settle returns. Scores alone cannot settle
cancellation/void contracts. Keep unresolved/incomplete/rejected observations
visible. Report net paper return, log loss versus normalized book midpoints,
and game-date block intervals; repeated polls and both sides are not independent.

Promotion is manual and disabled. Prerequisites: at least 200 settled games on
30 dates under a frozen policy, positive lower 95% date-block interval for net
profit, better proper scoring than market, calibration review, and a validated
injury/lineup-aware model with fresh supported inputs. These are prerequisites,
not a promise of profitability. No real orders or automatic paper-account trades.
