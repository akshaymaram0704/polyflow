# NBA pregame outcome research, protocol v2 (2026-12-02)

This is a separate target from the five-second price-movement pilot. Predict whether the home team wins a completed NBA regular-season game, before tip-off. Do not expose this baseline as a Polymarket recommendation or enable execution.

Data-quality correction: the first run included seven All-Star games because ESPN labels them season.type=2. Version 2 additionally requires both teams to belong to the 30 verified NBA franchise IDs (ESPN IDs 1–30, checked against its teams endpoint on 2026-12-02). Preserve the invalid v1 run and label a corrected rerun as exploratory/reused historical holdout. A new prospective holdout is required before stronger claims; no parameters were changed in response to test performance.

## Frozen experiment

Use ESPN's public NBA scoreboard endpoint, one calendar month per request, October 2024 through April 2026. Preserve original responses, retrieval times and SHA-256 hashes. Keep only completed regular-season games, exclude neutral sites, duplicate IDs and malformed or tied results. Do not use API-provided current team records, rankings, odds or summaries as historical features. Retrospective results can contain corrections; this source is not an archived point-in-time feature service.

Split complete UTC game dates chronologically into 60% training, 20% validation and the newest 20% test. Use a conservative 48-hour result-availability embargo for rating updates; it is an explicit offline timing assumption, not a verified result-publication timestamp. Evaluate sequential forecasts with the frozen algorithm; earlier test outcomes may update ratings only after that embargo. No future game result may affect an earlier forecast. Each game appears exactly once.

Start all teams at 1500 Elo. Precommit K in {10, 20, 40} and home advantage in {0, 50, 100} Elo points. Select the pair with minimum validation log loss (tie-break K then home advantage). Freeze selection, dataset hash, protocol hash and code hash before reading test scores. The baseline is the training-period home-win rate, frozen for validation and test. Also report 50/50. Metrics: mean log loss (primary), Brier score, accuracy, reliability bins and game-date-block bootstrap interval for the paired log-loss improvement. The bootstrap is descriptive: serial/team dependence remains.

A research improvement requires at least 1% lower test log loss than the frozen home-rate baseline and a positive lower bound of the descriptive 95% date-block interval. This is not sufficient for production promotion. Never infer monetary returns from accuracy, Brier score or win rate.

## Missing evidence before actionable NBA picks

- Join NBA game IDs, teams, tip-off and exact settlement rules to verified Polymarket outcome IDs; ambiguous mappings must block recommendations.
- Collect pregame executable bid/ask depth, current fee schedules and timestamped model forecasts prospectively. Compare with the contemporaneous market-implied baseline and measure calibration over several independent game periods.
- Obtain historical and live roster, injury/availability, rest, travel and possession-adjusted team strength with reliable publication timestamps. Do not backfill current injury reports into historical games.
- Evaluate profit after entry/exit fees, spread, slippage, delay and liquidity, with event-level exposure caps. Require uncertainty-adjusted positive expected value, not simply low share prices or high win probability.
- Calibrate on a separate earlier calibration window, evaluate later reliability/log loss, and freeze before the final test. More model complexity comes after the baseline and data-quality checks.
- No wallet execution until authentication, isolated accounts, user-controlled signing, order reconciliation and unknown-order recovery are implemented.

## Sources

- [ESPN NBA scores](https://www.espn.com/nba/scoreboard): publisher of the game results. Public API access is best-effort and can change; respect errors and do not bypass access restrictions.
- [Probability calibration](https://scikit-learn.org/stable/modules/calibration.html): reliability diagrams and proper probability scoring.
- [Time-series cross-validation](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html): ordered splits and gaps; this protocol additionally groups by game date.
- [Polymarket fees](https://docs.polymarket.com/trading/fees): fees depend on the market; fetch current schedules rather than infer profitability from quoted price.
- [Backtest overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf): repeated strategy selection can overfit backtests.
- [Queue imbalance](https://arxiv.org/abs/1512.03492) and [order-flow imbalance](https://arxiv.org/abs/1011.6402) study short-horizon equity price behavior. Their evidence does not establish an NBA game-outcome or Polymarket trading edge.
