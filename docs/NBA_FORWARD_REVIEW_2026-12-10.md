# NBA paper review — December 10, 2026

The main model is **not ready for real money**. The current paper cohort remains
unchanged and the Azure recorder continues to collect and settle it. This review
diagnoses observed results; it does not promote, retrain, or overwrite either model.

## Observed performance

Snapshot: December 10, approximately 10:15 p.m. America/Chicago. Only official
CLOB resolutions count as realized returns. The two models are alternative $300
experiments, each using $20 fee-inclusive entries; their dollars are not pooled.

| Measure, December 2 onward | Main team model | Availability challenger |
| --- | ---: | ---: |
| Settled bets | 20 | 15 |
| Wins / losses | 8 / 12 | 7 / 8 |
| Settled entry cost | $400.00 | $300.00 |
| Net realized paper P&L | **−$49.95** | **+$4.82** |
| Return on settled stake | −12.49% | +1.61% |
| Unsettled entries | 1 ($20) | 3 ($60) |
| December 10 settled P&L | +$41.66 | +$29.31 |

Remaining: Denver for both models; Phoenix and Sacramento for the challenger.
These are previously frozen paper entries, not executable new recommendations.
The dashboard will change when official payouts arrive.

The completed initial December 2–8 test was negative for both: main −$91.61
(5–10), challenger −$24.49 (5–7). A seven-day wait did not establish readiness.
The main model's end-of-day realized peak-to-trough drawdown reached $180.24.
Its nine selected bets on December 5–8 all lost, costing $180. That concentration
is a warning about sizing and uncertainty, not proof that any one feature caused it.

## Findings and their limits

1. **Forecast probabilities have underperformed the market.** Across all 38
   resolved main-model forecasts, including no-bet games, log loss is 0.698855
   versus 0.632046 for the normalized contemporaneous book midpoint. Brier score
   is 0.248141 versus 0.221762; lower is better for both. The recorded date-block
   interval for log-loss improvement is −0.182948 to −0.000423. There are only
   eight resolved game dates, and this interval does not remove dependence among
   teams or support repeated-testing claims. It is an adverse diagnostic, not
   proof of a stable long-run disadvantage.

2. **The selected apparent edges are too optimistic in this sample.** Across
   the 20 settled bets, the model expected 11.052 wins; normalized market prices
   implied 8.460, and eight won. Model-implied profit was +$112.74 versus realized
   −$49.95. On December 7 it assigned Miami 69.7% against a market estimate of
   39.5%, and Chicago 73.0% against 52.5%; both lost. These examples identify
   forecasts to investigate, not a hindsight rule to exclude particular teams.
   The fixed three-percentage-point entry buffer is not an uncertainty estimate.

3. **Fees are a drag, but do not explain the loss.** Settled entries incurred
   $11.10 in modeled fees and $0.39 in explicit slippage buffers. Removing fees
   while holding the same recorded shares fixed leaves −$38.84. This calculation
   is not a resized no-fee strategy backtest. The implementation's per-share fee
   formula matches the [current official fee documentation](https://docs.polymarket.com/trading/fees),
   and frozen records use observed per-market parameters, not an assumed flat charge.

4. **The main model cannot interpret the most relevant player news.** It is a
   regularized logistic model of three inputs: season-regressed Elo, recent
   scoring margins, and rest. Its fitted coefficients were trained through
   April 13, 2026; current-season game results update the live features, but the
   coefficients remain frozen. Injuries and lineups shown beside its forecast
   do not change its probability. No confirmed starting pair was present for
   any of its 21 entries; 40 of 42 team lineups were expected and two confirmed.
   Two entries lacked complete official reports. The research policy deliberately
   allows this; a real-money policy should not silently inherit that behavior.

5. **The injury challenger is not a proven replacement.** It scores worse than
   the market on its 35 resolved forecasts (log loss 0.707770 vs 0.655049), and
   its historical paired test did not improve on the team baseline. It learns
   aggregate missing minutes/points and status associations, not causal effects
   of individual injuries or confirmed starting units. Its +$4.82 is too little
   evidence to declare it successful. Its coverage differs, so comparing the
   two unpaired P&L totals does not isolate the benefit of injury information.

## Integrity checks

The exported journal contains 82 frozen forecasts and 73 official settlements.
Its record checksum is
`4d237f30d271f5978017fed2c0357dcc1d7a139a65da0082fe9b7d9b21529c7e`.
The audit verifies settlement market identity, rules, winners, entry costs,
break-even probabilities, net payouts, and separation by policy/model.

I checked 132 archived source files against their receipt hashes and reproduced
all 43 main-model forecasts from the exact saved schedule/results inputs and
the frozen model, with zero probability difference. All 164 paired-outcome
fill fee calculations and quote/capture timing checks passed. The lineup parser
recognizes provider-confirmed cards in those saved pages; the absence of both
confirmed teams at the selected capture time is not evidence of a universal
parser failure. No arithmetic or forecast-replay inconsistency was found in
this audit. Source correctness and real execution remain separate limitations.

At verification, all four cloud containers were healthy. The NBA worker had
been running for five days, settlement checks reported no errors, no active
collection gap existed, and the December 10 backup service finished successfully.
The local dashboard tunnel is not required for cloud collection.

## Improvements to validate before real money

These are proposed next experiments, **not deployed changes or established edges**.

1. Use market probability as the benchmark and test a regularized market-anchored
   model that learns whether team/player information adds anything beyond it.
   Compare against market-only, frozen team-only, and simple blends. Fit weights
   and calibration only on chronologically earlier data. Do not choose a blend
   by maximizing returns on these already-viewed games.
2. Improve player inputs with verified IDs, projected playing time, rotation
   changes, restrictions, and replacement-player impact. Separate new absences
   from absences already reflected in recent team form. Keep the main model
   as a control and require paired out-of-sample improvement before promotion.
3. Evaluate a separately versioned decision window nearer tipoff, after both
   lineups and official reports are fresh and confirmed; skip when unavailable.
   Preserve the existing 15–30 minute experiment. Capture book movements from
   entry to a fixed pre-tipoff checkpoint, so later testing can measure closing
   line value alongside P&L. Closing line value is a diagnostic, not proof of profit.
4. Evaluate probability calibration on future observations, including reliability
   bins with counts and uncertainty. A three-point modeled difference can be
   much smaller than model error. Calibrators must be fitted separately from
   their evaluation data. See [probability calibration](https://scikit-learn.org/stable/modules/calibration.html)
   and [time-ordered validation](https://scikit-learn.org/stable/modules/cross_validation.html#cross-validation-of-time-series-data).
5. Test more adverse execution assumptions and verify actual fills on the exact
   venue intended for use. Paper depth is not a fill guarantee. Different venues
   have different books, contracts, fees and access requirements; these recorded
   CLOB results must not be assumed to transfer to another venue.
6. Add explicit exposure and loss limits before any live workflow. A $20 entry
   uses 6.67% of an initial $300 bankroll; six simultaneous entries commit 40%.
   The $20 minimum must cause a skip when it conflicts with a future risk cap,
   never force an oversized entry. Do not increase to $100 to recover losses.

The existing frozen protocol requires at least **200 resolved forecasts across
30 game dates**, positive lower 95% date-block net-profit evidence, better proper
scores than the market, calibration review, and validated fresh player inputs.
Those are prerequisites, not an automatic promotion or a sample-size guarantee.
The review must also have enough actually selected and settled bets to assess
the strategy; hundreds of no-bet forecasts alone cannot validate profitability.
Neither model currently satisfies these requirements. Any changed strategy needs
its own frozen version and future evaluation; December 2–10 is now development
evidence and cannot be relabeled an untouched test for that strategy.

## Reproduction

Export via `python -m app.nba.journal export NEW_PATH.json` on the recording host,
then copy that evidence to the research machine. Run:

```sh
python -m research.nba_forward_audit JOURNAL.json --out NEW_AUDIT.json
```

The offline auditor refuses invalid checksums, duplicated policy/model/game
records, inconsistent selected assets, mismatched official settlements, and
incorrect cost/P&L arithmetic. It never fits a model or writes to the journal.
The output separates pending stake, proper scores on all resolved forecasts,
selected-bet returns, fee attribution, and daily drawdowns for each model/policy.

Validation: 31 focused audit, execution, bankroll and journal tests passed, plus
Ruff lint. Evidence and machine-readable audit outputs are retained in the
workspace's `outputs/polyflow-audit-20261210/` directory; raw exports are not
added to Git. No live orders, wallet connection, policy change or cloud redeploy
was performed for this review.
