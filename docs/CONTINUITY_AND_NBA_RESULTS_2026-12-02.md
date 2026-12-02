# Continuity, paper usability and NBA research — 2026-12-02

The local app is usable for fresh sports quote discovery and explicit paper trades. It is not a public multiuser wallet product, and no validated model picks are available. Main, public deployments and live orders remain unchanged.

## Recording evidence

A bounded public WebSocket capture ran from 18:10:04 to 18:30:06 UTC (20 minutes plus shutdown): 36,436 persisted raw events, 9,208 samples, 20 markets. It used one transport connection and recovered all 16 rejected outcome-book updates (8 crossed/locked books, 4 timestamp reversals, 4 delta mismatches). No outcomes awaited snapshots at shutdown. Healthy outcomes retained their rolling features; recovered outcomes started new continuity segments. SQLite integrity passed and the persisted feed ended STOPPED.

Official WebSocket subscription updates request fresh snapshots for affected assets without resetting the entire market stream. See [Polymarket real-time data](https://docs.polymarket.com/market-data/realtime-data). These are measured operational results, not evidence of improved investment returns.

Frozen DB SHA-256: `9ad1893048552cc79b61a1cdf17ba54e12c6a78442f3c8d22d6d6caf1cc3122e`.

## Five-second price experiment

909 eligible non-overlapping examples from 20 markets; purged train/validation/test counts 540/170/182. Validation selected Ridge alpha 100 from the predeclared 1/10/100 grid. Test RMSE was **0.03723¢**, versus **0.03706¢** for no price movement and **0.03763¢** for the existing alpha-10 candidate. Only one test observation had a nonzero move. The candidate did not beat the no-movement baseline and remains disabled. The report also records 25 labels excluded across continuity changes and 4,505 late future quotes; no missing target was imputed.

Dataset SHA-256: `78fb7bcb30d7293a5e61ca32c268c1665b7094ed639fac96416f666742f1227d`.

## NBA outcome baseline

Collected 19 monthly public ESPN scoreboard responses covering October 2024–April 2026, retaining raw files, retrieval times and checksums. The NBA CDN schedule returned HTTP 403; it was not bypassed. An initial source-quality check found seven All-Star games mislabeled as regular season. That invalid run is retained; corrected results below use 2,450 completed games and 30 verified NBA franchise IDs. Neutral venues and non-regular-season games were excluded.

The chronological split groups complete game dates, and Elo updates use a conservative 48-hour result-availability assumption. Settings were selected on validation from the predefined grid, then frozen. Because the data-quality fix reused historical test dates, these are **exploratory corrected results, not a new untouched holdout**. No parameters were changed in response to test performance.

| Split | Games | Model log loss | Frozen home-rate log loss | Model Brier |
|---|---:|---:|---:|---:|
| Training | 1,471 | 0.6331 | 0.6885 | 0.2213 |
| Validation | 463 | 0.6682 | 0.6897 | 0.2370 |
| Historical test | 516 | 0.5738 | 0.6862 | 0.1940 |

Selected Elo K=10 and home advantage=50. Test period: January 31–April 13, 2026 UTC. Paired log-loss improvement was 0.1125; descriptive date-block bootstrap interval [0.0876, 0.1373]. These intervals do not eliminate serial/team dependence. Accuracy was 72.87%, which is **not a trading return or evidence of beating betting markets**. No historical Polymarket odds, transaction costs, injuries or lineup snapshots were used. A prospective market comparison is required. The report is registered as disabled research only.

Dataset SHA-256: `7bfe6e89234da03678d0193afc984a02b63d67df5d80830b966db7e29f7d3e0f`.

## Functional checks and fixes

Browser walkthrough on real public data: searched Nuggets; created a $1,000 simulated portfolio; previewed and bought $10 of the 76ers outcome; inspected its reconciled portfolio; previewed and closed all shares; verified both fills and the rejected attempt in Activity. Final cash/equity was $998.97053 with no open positions, $0.67783 fees and -$1.02947 realized P&L. This immediate round trip is an execution test, not a recommended trade or model result.

The walkthrough exposed missing global-control initialization: the UI said enabled while the executor rejected a new account. Setup now creates the control record only if absent, existing emergency stops are preserved, and status treats missing control as paused. A selected outcome disappearing from the feed no longer silently selects another market. Freshness, conditional payoff and break-even probability are explicit. Strategy auto-paper execution now has a separate default-off flag.

Automated checks cover source continuity/recovery, missing and stale data, NBA future-result leakage, frozen dataset identity, paper accounting, pause semantics, production localhost authentication and recorder-worker failure. Browser search, setup, preview, buy, close, portfolio and audit were observed. The in-app browser could not capture screenshots; Chrome subsequently verified the desktop and phone-sized market layouts. The narrow navigation was corrected to occupy its own row.

Production Compose passed an isolated local Docker smoke test with PostgreSQL 16, Redis 7, migrations, supervised worker and production access controls. Readiness returned 200 with both dependencies healthy; unauthenticated portfolio access returned 401; authenticated setup returned 200; and 10 fresh public outcomes were observed. The temporary stack and its test volumes were cleaned up. Failure-injection tests verify HTTP 503 on required dependency failure. No remote deployment was launched.

Local validation: 205 Python tests passed; the dedicated PostgreSQL concurrency test was skipped in that SQLite test invocation. Nine frontend tests, Ruff lint/format, JavaScript syntax, shell syntax and migration drift checks passed. The separate Docker smoke above exercised PostgreSQL and Redis. GitHub CI results for the new commit must be checked separately; previous green runs do not validate this revision.

## Next evidence needed

NBA game-to-contract identity and settlement-rule mapping; timestamped injuries/lineups/rest/travel; current-season inputs; prospective forecast calibration against market odds; after-fee executable expected value; per-event exposure limits; persistent hosted capture with disk budgets, backup restoration and alerts. Wallet execution additionally needs user authentication/isolation, user-controlled signing and order reconciliation. See [NBA protocol](NBA_OUTCOME_PROTOCOL.md) and [deployment guide](DEPLOYMENT_READINESS.md).
