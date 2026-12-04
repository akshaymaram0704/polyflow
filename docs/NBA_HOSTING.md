# Always-on NBA paper capture

The December 2 gap coincided with macOS clamshell sleep and failed DNS lookups.
Idle-sleep prevention cannot make a closed or offline laptop record market data.
The temporary local process was also absent on December 3. A supervisor improves
recovery, but an online host is required for independence from the laptop.

## Deployed student host

On December 3, 2026, capture moved to the operator's Azure for Students host.
The subscription spending limit is **On**; a payment card, pay-as-you-go upgrade,
cap removal and separately billed products are not authorized. See
`AZURE_FREE_HOSTING.md` for the deployed resources, credit limits and operations.
The cloud recorder continues independently when the laptop or dashboard closes.
The original local journal remains intact; its NBA launchd auto-start is disabled.

This first host runs the NBA collector, private API, PostgreSQL and Redis.
It does not run the unrelated high-volume tick recorder or model fitting jobs.
The local full app remains separate from the hosted NBA journal. Real-money execution stays
disabled. Models, $20 entry rules, $300 starting bankroll, and December 2–8 cohort
remain unchanged. This is a single-operator research service, not a public product.

## Setup and evidence-preserving cutover

1. Create the approved server with an SSH key. Allow SSH only from the operator's
   IP. Do not open ports 8000, 5432 or 6379. Verify the SSH host key through the
   provider console before using SSH; do not disable host-key verification.
2. Review `tools/prepare_nba_host.sh` at the exact tested commit. Transfer it to
   the new host and run `sudo bash prepare_nba_host.sh FULL_COMMIT_SHA`.
   The script generates secrets on the server, binds the API to loopback and
   starts API/database/cache only. Capture is intentionally not started yet.
3. Before a capture window, pause the local NBA supervisor, then export its latest
   journal using its existing database configuration:

   ```sh
   python -m app.nba.journal export /path/to/new-nba-journal.json
   ```

   This exports frozen entries, official settlements, coverage slates, check
   timestamps and injury-report evidence, with a SHA-256 checksum. It does not
   copy unrelated trader histories, account trades, credentials or tick data.
   Keep the original database and raw NBA archive intact as provenance/backups.
4. Transfer the journal to the host over SSH. Import into the private API container:

   ```sh
   cd /opt/polyflow
   docker compose -f compose.production.yml exec -T api python -m app.nba.journal import /dev/stdin < /path/to/nba-journal.json
   ```

   Import is atomic, checksum-verified and idempotent. Conflicting values abort
   instead of replacing evidence. Verify both model balances, frozen entries and
   settlements before enabling capture. The new host refreshes current sources;
   it must not treat an imported historical report as fresh.
5. Start the dedicated collector:

   ```sh
   docker compose -f compose.production.yml --profile nba up -d --build nba
   docker compose -f compose.production.yml exec -T nba python -m app.nba.worker --check
   curl --fail http://127.0.0.1:8000/product/alpha/nba
   ```

   Require fresh comparison timestamps, matched outcomes, current injury status,
   successful settlement checks and a healthy recorder heartbeat. Public source
   reachability must be verified from the selected host. Only then complete the
   cutover. Do not run a second independent paper bankroll and pool its results.
6. Connect privately from the laptop:

   ```sh
   ssh -N -L 127.0.0.1:8002:127.0.0.1:8000 -i PRIVATE_KEY polyflow@SERVER_IP
   ```

   Open http://127.0.0.1:8002/dashboard#/nba . Closing the tunnel or laptop does
   not stop the server. The operator token in the server's `.env` is needed only
   for authenticated account actions; never paste it into a URL or commit it.
7. The deployed host uses `tools/backup_nba_azure.py` through the daily
   `polyflow-backup.timer`. It stores PostgreSQL and raw NBA sources in private
   off-host blob storage using the VM identity. A downloaded dump was restored
   into a disposable PostgreSQL database and all frozen entries matched.
   `backup_nba_host.sh` remains available for a local-disk backup, but that alone
   does not protect against losing the server.

## Runtime recovery

The NBA process runs independently of API requests, tick recording and training.
Its parent restarts a crashed child or one whose event-loop heartbeat stops for
120 seconds. Database locks and immutable journal keys protect against duplicates;
an archive ownership lock prevents two local supervisors. Each comparison and
settlement pass has a 90-second deadline, so a hung request releases the next pass.
Docker `unless-stopped` restarts the supervisor if the container exits or the host
reboots. The API reads the same NBA volume in read-only mode.

The dashboard distinguishes process health, collection errors and recovery. Whole
collection failures during known capture windows save their actual reason.
Restarting never extends the 15–30-minute window, backdates a quote, rescales an
entry or infers a settlement. Provider outages, host/network failure or an operator
shutdown can still cause missed games. Hosting improves availability; it does not
guarantee zero gaps or profitable bets.
