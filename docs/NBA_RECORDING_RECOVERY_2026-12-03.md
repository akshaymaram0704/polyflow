# Recording recovery and hosting preparation, December 3, 2026

## Cause and honest coverage

macOS recorded clamshell sleep beginning at 7:08 p.m. Chicago on December 2,
followed by intermittent maintenance wakes. NBA requests logged DNS failures from
7:25 p.m. until normal collection resumed around 7:50 p.m. The last successful
comparison before that gap was 7:24:07 p.m. Sacramento–Phoenix's 7:30–7:45 p.m.
capture window was missed. It remains missing in both model cohorts; no trade,
price or probability has been reconstructed after the game. The API process was
also absent when checked at noon on December 3.

## Changes

- A dedicated supervised NBA process isolates collection from API traffic and
  unrelated market recording. It restarts on child exit or a 120-second heartbeat
  stall. Capture and settlement passes have 90-second deadlines.
- Parent/collector ownership locks prevent two supervisors from sharing one
  archive. A child exits if its supervisor disappears. Database transaction locks
  and immutable entry keys remain the final duplicate-entry protection.
- Failed whole-cycle attempts record their error against known capture windows.
  Continuity history retains observed gaps and recovery timestamps; the UI shows
  recorder health separately from collection freshness. Missing or stale data
  still blocks entry; the selection window and model artifacts are unchanged.
- Local API and NBA services are now supervised by macOS LaunchAgents with restart
  and login startup. Their Python environment is persistent in Application Support,
  rather than temporary storage. An idle-sleep assertion expires December 9 at
  6 a.m. Chicago. It cannot override lid closure, poweroff or network loss.
- The Docker NBA profile includes a separate collector, shared read-only archive
  access for the API, heartbeat health checks, restart policies and bounded logs.
- The hosting setup is private by default. It starts API/database/cache, then
  requires an imported and verified journal before capture starts. The dedicated
  journal transfer refuses checksum failures, duplicate keys and conflicting
  values. It does not migrate unrelated tick data or credentials.

## Validation and results

271 Python tests passed locally (one PostgreSQL-only check skipped in this SQLite
run), plus 11 frontend tests, lint/format, JavaScript syntax, shell syntax and
Compose configuration checks. Real subprocess tests cover a crash, stalled
heartbeat, exclusive ownership and restart. Journal import tests cover atomic
rollback, idempotency and checksum/scope checks.

A 63-record copy of the real NBA journal was exported and restored into an isolated
database with an identical checksum. Both starting bankrolls and resulting balances
were preserved. The main model's four selected December 2 bets all settled as wins:
net +$88.63, balance $388.63. The separate availability challenger had three wins:
net +$75.98, balance $375.98. These are paper outcomes after modeled entry costs,
not validated real-execution profitability. Both cohorts still show one missed game.

The temporary local collector was restarted to settle/check outstanding evidence;
then the services were moved under macOS supervision. A controlled collector stop
verified automatic restart and renewed live collection. No frozen entry or official
settlement is changed by the recovery work. Later on December 3, the operator chose
Azure for Students with an enabled spending limit and no out-of-pocket charges.
The subsequent live cloud cutover is documented in `AZURE_FREE_HOSTING.md` and
`NBA_HOSTING.md`; the local NBA service is now disabled to prevent duplicate
independent capture. No paid-host approval is implied by this earlier report.

## Local service controls

The LaunchAgent labels are `com.polyflow.paper.api` and `com.polyflow.paper.nba`.
Their definitions are in `~/Library/LaunchAgents/`; logs remain in the existing
local run directory. To stop automatic restart before cloud cutover:

```sh
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.polyflow.paper.nba.plist
```

After cloud cutover, do not restore local capture without stopping cloud capture
and synchronizing its newer journal first. `launchctl enable` is also needed to
reverse the persistent disable of `com.polyflow.paper.nba`. Stop
the API separately with its matching plist when no longer needed. Keep both plists
and data until the remote journal, live quotes and recovery tests are verified.
