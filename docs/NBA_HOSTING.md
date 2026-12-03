# Always-on NBA paper capture

The December 2 gap coincided with macOS clamshell sleep and failed DNS lookups.
Idle-sleep prevention cannot make a closed or offline laptop record market data.
The temporary local process was also absent on December 3. A supervisor improves
recovery, but an online host is required for independence from the laptop.

## Deployment prepared for approval

Use an Ubuntu 24.04 server with at least 2 GiB RAM and 50 GiB disk. DigitalOcean's
bundled Basic 2 GiB / 1 vCPU plan is listed at $12/month before taxes, optional
backups and overage: https://www.digitalocean.com/pricing/droplets . Confirm the
actual checkout price; some regions use a different v5 resource-based catalog.
No account, payment, server or public deployment is created by this document.

This first host runs the NBA collector, private API, PostgreSQL and Redis.
It does not run the unrelated high-volume tick recorder or model fitting jobs.
The local full app continues separately until cutover. Real-money execution stays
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
   ssh -N -L 8002:127.0.0.1:8000 root@SERVER_IP
   ```

   Open http://127.0.0.1:8002/dashboard#/nba . Closing the tunnel or laptop does
   not stop the server. The operator token in the server's `.env` is needed only
   for authenticated account actions; never paste it into a URL or commit it.
7. Run `sudo bash /opt/polyflow/tools/backup_nba_host.sh` and test restoring its
   dump into a separate PostgreSQL database. Arrange daily execution on the host
   and a second backup copy outside the server. A backup on the same disk alone
   does not protect against losing the server. Preserve raw source archives too.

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
