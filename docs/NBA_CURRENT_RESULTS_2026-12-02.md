# NBA current-season model and executable market comparisons

The NBA model page is `/dashboard#/nba`. This is a research comparison screen;
there are no validated recommendations or real orders. The existing manual
paper preview works for exact NBA outcomes even outside the small websocket
market universe. Preview and submission each fetch an official executable quote.

## Observed results

The fixed experiment trained on 2,450 historical franchise regular-season games.
A regularized logistic challenger adds season-regressed strength, recent scoring
margin and rest. Its untouched current-season test contains 302 games with UTC
tipoff dates October 20–December 1, 2026. Eight more completed games are available
for current live team-state updates, bringing current-season collection to 310.

| Measure | Challenger | Existing fixed Elo | Training home-rate baseline |
| --- | ---: | ---: | ---: |
| Log loss (lower is better) | 0.617722 | 0.635187 | 0.694768 |
| Brier score (lower is better) | 0.213726 | 0.222870 | 0.250804 |
| Accuracy | 68.87% | 63.58% | 51.66% |

The paired date-block 95% interval for log-loss improvement over Elo is
**−0.004074 to +0.040449**. It includes no improvement. This test is not a
profitability backtest: historical executable books and contemporaneous fees
were not available. No parameters were retuned after seeing this test.

At the initial successful live check (20:04 UTC December 2), all **11 games / 22
outcomes** matched official Polymarket moneylines. Comparisons use both actual
order books, observed market-specific fees, minimum order size, depth and a
slippage buffer. The sports fee observed was rate 0.05, exponent 1; it is read
from each contract rather than hardcoded. No rebates are assumed.

## Availability is not yet an injury-adjusted probability

ESPN current-season results, injuries and game summaries are archived with URLs,
received times and SHA-256 hashes. Some ESPN status fields contradict their own
commentary. Current injuries are contextual evidence, not retrospectively
fabricated training features.

An official NBA PDF published at 2:30 p.m. ET December 2 was imported: 28 team
sections and 95 player statuses, including explicit unsubmitted reports. The
team/date/matchup structure and final-page unsubmitted sections were checked.
This is a timestamped snapshot; it does **not** automatically become fresh when
read again. Direct requests to NBA injury/lineup webpages returned HTTP 403.
No circumvention was attempted. The app marks official snapshots older than one
hour as stale. ESPN refreshes independently every five minutes.

Pregame ESPN summaries did not provide confirmed starting lineups. Starter flags,
if later present, are retained as unverified evidence. A supported reliable
pregame lineup feed and historical player-impact/availability dataset are still
needed before claiming an injury/lineup-aware forecasting model.

## Collection and forward test

Enable `POLYFLOW_NBA_ENABLED=true` in the worker environment. Current season
results refresh every 30 minutes; the schedule every minute; availability and
exact Gamma mappings every five minutes; executable comparisons every 30 seconds.
These are polling intervals, not a claim of tick-by-tick delivery. Quote labels
expire after 45 seconds and paper actions always recheck execution data.

The local launcher for this session enables collection. It runs while the
laptop and process stay awake. No remote deployment was performed. Production
Compose can opt in with the same flag; a named `nbadata` volume persists raw
research snapshots across worker container recreation. Back up both that volume
and Postgres. Raw snapshots are gzip-compressed, and collection pauses below
1 GiB free disk. There is no automatic pruning of research evidence.

Read [the frozen protocol](NBA_EDGE_PROTOCOL.md) before interpreting returns.
The worker freezes one research decision per game/model, 15–30 minutes before
tipoff, and records no-bet cases. This is a shadow journal, separate from the
user's paper portfolio. Original observations are never overwritten. Official
CLOB resolutions settle the journal; ambiguous/split payouts remain unresolved.
The API reports unresolved counts, net simulated P&L and date-block intervals.
Failed comparisons remain in the raw cycle archive. Missed collection windows
are not reconstructed later and must be audited against the saved schedule.

At implementation time there are **zero settled forward games**. Manual promotion
requires more evidence; collecting 200 games alone cannot enable picks.

## Reproduction and provenance

`research/results/nba-current-20261202/` contains the frozen artifact, evaluation,
current test games and exact trainer/feature sources retained as `.py.txt`.
The application artifact and training history live in `app/nba/data/` so runtime
inference does not require sklearn. Later lint-only edits changed source hashes;
the frozen source copies retain the hashes in `model.json`, and a regression test
checks feature equality over every training game. To replay the original fit,
use those two frozen files in an isolated checkout with the original filenames;
do not overwrite the working implementation or retune the saved test.

Raw current-season receipts are in the evaluation; the prior historical dataset
and source receipts were retained in the earlier continuity report. The session
output manifest additionally hashes current code, data, reports and test receipts.

Official PDF import (requires the research extras) accepts only a URL actually
linked from the NBA report page:

```sh
python -m research.nba_injury_report --url DISCOVERED_OFFICIAL_PDF_URL \
  --out research/data/nba/official-injuries.json
```

Primary references: [NBA injury reports](https://www.nba.com/players/injury-report),
[NBA lineup page](https://www.nba.com/players/todays-lineups),
[Polymarket fees](https://docs.polymarket.com/trading/fees),
[Polymarket market discovery](https://docs.polymarket.com/market-data/discover-markets).

## Verification

Local validation: 221 Python tests passed (one dedicated PostgreSQL concurrency
case skipped in the SQLite run), nine frontend contract tests passed, Ruff
lint/format and JS syntax passed, and Alembic reported no migration drift.
New regressions cover causal features, exact game/market matching, injury report
game/date matching, fees removing apparent edges, stale/crossed/thin books,
minimum order size, immutable forecast selection, official settlement identity,
and NBA outcomes reaching the manual paper workflow. Docker builds and serves
the packaged portable model without installing research dependencies.

Browser checks verified the NBA comparison page, injury details, exact 76ers
handoff and a fresh $10 paper preview (no submission). Desktop and narrow Chrome
layouts were inspected; narrow outcome cards keep prices and actions together
without horizontal scrolling. Asset URLs are versioned for the new build.
