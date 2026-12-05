# NBA availability experiment and live collection — December 2, 2026

The first availability challenger did not improve the paired retrospective test. It
is saved for prospective research, with recommendations and automatic promotion off.
It does not replace the existing team-form forecast or execute account trades.

## Fixed experiment result

The frozen protocol is `NBA_AVAILABILITY_PROTOCOL.md`. Training used 2,239 eligible
2024–26 games. The same-game test covers 246 of the previously reviewed 302 current-
season games (81.5% coverage). Across training and test, 255 games lacked a complete,
timely two-team injury snapshot and 12 failed exact identity/tipoff matching.

| Metric (246 paired games) | Team-only baseline | Availability challenger |
| --- | ---: | ---: |
| Log loss, lower is better | 0.620556 | 0.623096 |
| Brier score, lower is better | 0.214597 | 0.216195 |
| Winner accuracy | 69.51% | 66.67% |

Mean log-loss improvement is **−0.002540**, with 95% date-block interval
**[−0.023297, +0.017021]**. The estimate is slightly worse and inconclusive. These
outcomes were already inspected in earlier research; this is **exploratory**, not a
new untouched holdout. Historical executable odds/fees are absent, so no historical
profitability result is claimed. Coefficients describe associations, not causal
injury effects. Longer-term absences may already be reflected in team strength;
prior minutes/points are a crude player-impact proxy. Do not tune this same test.

Model ID: `fda60a67b671baafe9bc5c865e7f9a40154e9069f3dd75e8177796e2a696de5a`.
Artifacts, paired predictions, receipts and original frozen source are under
`research/results/nba-availability-20261202/`. Later runtime edits add live-input
validation, source refresh and formatting; frozen training sources remain unchanged.
A regression test checks the shared historical feature behavior.

## Sources and provenance

The independently downloaded [NBA-derived archive](https://github.com/llimllib/nba_data)
provides timestamped official injury reports, player logs and schedules. Source
semantics and omissions are described in its
[data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md).
Eighteen season-partition Parquet captures are checksummed in the experiment receipts.
These are retrospective downloads and may contain revisions, omitted unmatched players
and incomplete reports; publication time alone does not prove contemporaneous receipt.
No archive implementation code was copied.

The November 16, 2026 6:45 p.m. Eastern report was downloaded directly from the
[NBA PDF](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-16_06_45PM.pdf).
Sampled Bulls/Cavaliers player names and statuses match the archive rows at 23:45 UTC.
PDF SHA-256: `01387f6b3c75073d0d369d853bc5c8c854d4f337d625acd3ab03de6d1c040e74`.
This is a spot-check, not an exhaustive archive audit.

[RotoWire's public lineup page](https://www.rotowire.com/basketball/nba-lineups.php)
explicitly separates expected and confirmed lineups. The app validates five unique
starters and exact game/date/time, records the first observation of each confirmed
set, rejects post-tipoff confirmation and expires observations after five minutes.
Fresh official Out conflicts block use. Today at 20:55 UTC all 22 teams were still
marked **EXPECTED**; there were no provider-confirmed pregame lineups to claim.
No historical starter flags were substituted for pregame evidence.

## Live results and operating limits

At **20:55 UTC / 2:55 p.m. Chicago**, all 11 upcoming games / 22 outcomes matched exact
Polymarket moneylines. Ten games had complete live availability inputs after the
player-role refresh; Minnesota/Clippers had not submitted official reports. Four
baseline outcomes and two challenger outcomes passed the predeclared research cost
filters at that instant. They are **not validated picks**, and their prices expire.
Both models use the same actual CLOB books, per-market fees, minimum size, conservative
depth participation and slippage assumptions. The challenger has a separate model-ID
journal so it cannot overwrite earlier baseline forecasts. Both had zero frozen or
settled forward games because the first tipoff was still several hours away.

The [4:00 p.m. Eastern official report](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-02_04_00PM.pdf)
was successfully retrieved and parsed at 21:01 UTC. Direct HTTP access to the NBA
index still returns **403**, but the official public PDF host is accessible. After
index discovery fails, the worker now checks at most three current/past quarter-hour
slots using the filename convention observed in the NBA index. An address is not
evidence: only a successful official-host response with a matching embedded report
timestamp, accepted layout and age below one hour can replace the snapshot. Missing
files, redirects to another host or mismatched headers do not refresh old data.
This operational fallback was added after the model experiment; no model, training
feature or selection threshold changed. PDF SHA-256:
`9b7837fcf6257ad9c51528228f4ee355544302c5187c5324081a951bdaa29f7c`.

The worker refreshes official reports every five minutes. Missing, incomplete, stale
or ambiguously mapped reports make the challenger unavailable. Role facts refresh
every six hours, validating upstream update times, and expire after 36 hours.
RotoWire refreshes every minute; live market comparisons continue every 30 seconds.
The public report-file fallback is verified locally, but is not a contracted feed
and depends on the publisher retaining its filename convention and accessible host.
Hosted collection remains necessary when this laptop is off.

Next evidence to collect: timestamped confirmed lineups and status changes, paired
pregame forecasts, executable prices/fees and official settlements. The next player-
impact experiment should be predeclared on new data and test incremental availability
changes against team form and market probabilities. More complex fitting alone is
not evidence of an edge.

## Reproduction and verification

Install `.[dev,research]` for research, or `.[nba]` for the worker's Parquet/PDF source
adapters. Docker includes the NBA adapters; portable inference has no sklearn dependency.
Download the documented `stats/{dataset}/season={2025,2026,2027}/data.parquet` files
from `https://basketball-data.billmill.org/nba/` for injury_report, player_game_logs,
schedule, team_seasons, player_seasons and team_game_logs. Keep each `{dataset}-{season}.parquet`
with a matching `-receipt.json` containing URL, UTC received_at and SHA-256. Then:

```sh
python -m research.nba_availability --sources /path/to/captured-partitions \
  --out /path/to/new-experiment --roles-out research/data/nba/player-roles.json
```

An existing completed evaluation is not overwritten. A new run on the same outcomes
is still retrospective research. Freeze protocol changes before viewing new results.
The live worker is enabled with `POLYFLOW_NBA_ENABLED=true`; retain its NBA archive
volume across restarts. Official PDF import remains available via
`python -m research.nba_injury_report --url <discovered-official-PDF> --out research/data/nba/official-injuries.json`.

Validation: 251 Python tests passed; the separate PostgreSQL test was skipped in the
local SQLite run. Nine frontend tests, Ruff lint/format, JS syntax and Docker build /
artifact import passed. Desktop and narrow Chrome UI were inspected; the challenger
comparison was adjusted to stack on mobile. Exact-revision remote CI is recorded in
the PR. No public deployment, main merge, account trade or real-money order occurred.
