# Azure student hosting: no out-of-pocket charges

The operator chose Azure for Students on December 3, 2026 and does not authorize
paid hosting, a payment card, pay-as-you-go conversion or removing the spending
limit. Capture moved to Azure on December 3 at approximately 7:20 p.m. Chicago
time after an exact 67-record journal transfer. The former local NBA collector
is disabled; its original database is retained. Closing the laptop no longer
stops the hosted NBA recorder.

## Enrollment and billing boundary

Use https://azure.microsoft.com/en-us/free/students/ and its **Start free** flow.
The user completes Microsoft sign-in, school verification, any identity checks,
and acceptance of subscription terms. A school email alone does not establish
eligibility: Microsoft requires a qualifying full-time college/university student
age 18 or older. Do not substitute the standard paid or card-backed trial.

Before provisioning, verify the actual subscription is **Azure for Students**,
is enabled, has its spending limit **On**, and shows remaining student credit and
the offer's end date. Do not deploy to an existing pay-as-you-go or institution
subscription as a fallback. If the account cannot meet these conditions, stop.

Student credit is currently $100 valid for 12 months, renewable while eligible.
This is not an unconditional promise of free, uninterrupted hosting forever.
The spending limit disables services when credits are exhausted; preserving the
no-charge requirement takes priority over keeping the collector running.

Never add separately billed Marketplace products, support plans, licensed images,
Defender paid tiers or other add-ons. Some external products bypass credit-based
spending limits. Use a plain Ubuntu image with no software-license surcharge.
Budget alerts are notifications, not spending caps. They cannot replace the
subscription spending limit.

## Resource selection after enrollment

1. Inspect the account's actual free-service allowances, VM quota and regions.
   Microsoft's public page lists 750 monthly hours each of B1s, B2pts v2 and
   B2ats v2 for eligible new accounts for 12 months. Do not infer eligibility from
   the public offer page alone. All are small sizes; verify available memory.
2. Price the whole host: compute, OS disk, public IP, outbound traffic and backup
   storage. A free VM allowance does not imply all attached resources are free.
   Usage outside an allowance may consume student credit, but must remain behind
   the enabled spending limit. Record the estimate and credit runway.
3. Prefer one small Linux VM. The existing Docker stack recommends 2 GiB RAM;
   a smaller free-eligible size requires a resource/recovery check before use.
   Do not run model fitting or the high-volume non-NBA tick stream on this host.
4. Use a dedicated resource group and SSH key. Restrict SSH to the operator's IP;
   keep the API bound to localhost, with no public database/cache ports. Access
   the dashboard through an SSH tunnel. No paid domain, Bastion, load balancer,
   managed database, or container registry is needed for this single-host setup.
5. Follow `NBA_HOSTING.md` for exact-commit installation and journal cutover.
   Validate source reachability, fresh quotes, current official reports, separate
   bankroll balances, immutable entries, reboot/crash recovery and backups before
   calling hosting complete. Do not stop local capture for an unverified host.
6. Record renewal/credit dates and keep a verified off-host backup. If credits or
   eligibility end, stop or migrate within a free allowance; never enable billing
   automatically.

## Deployed resources and cost boundary

The dedicated `polyflow-nba-free` resource group is in `northcentralus`, inside
the operator's **Azure for Students** subscription, not the university's shared
subscription. Actual account allowances showed 750 monthly Linux B2ats v2 hours.

| Resource | Configuration | Credit exposure after applicable free amounts |
| --- | --- | --- |
| VM `polyflow-nba` | One Standard_B2ats_v2, Ubuntu 24.04, 2 vCPU / 1 GiB RAM, 2 GiB swap | Covered by the verified 750-hour allowance during its eligible term |
| OS disk | 64 GiB Standard HDD LRS | Approximately $3.008/month plus transactions |
| Public IP | One Standard IPv4, SSH restricted to operator IP | Conservatively $0.005/hour, about $3.65/month |
| Private backup | Hot LRS, seven daily database dumps and one cumulative source archive | Bounded below the verified 5 GB allowance |

Disk and IP conservatively consume about **$6.66/month of student credit** if
no corresponding free meter applies, plus usage-dependent operations/egress.
This is an estimate, not a bill or a guarantee of twelve months of uptime.
The initial $100 student credit expires **December 3, 2027**. Renew while eligible;
the VM's introductory free allowance does not necessarily renew with the credit.
No payment card or paid subscription conversion was added. A plain Canonical
image has no Marketplace plan. No Bastion, registry, managed database, paid
Defender tier, support plan or licensed add-on was provisioned.

The authoritative protection is the subscription's `subscriptionPolicies.spendingLimit`
value **On**. If credit/eligibility ends, stop or migrate; do not remove the cap.
Azure may stop services rather than permit continued usage. There is no promise
of permanently free uninterrupted hosting or protection against later account
changes made outside this setup.

## Access and operations

The API listens on the VM's loopback port 8000. PostgreSQL and Redis have no
public ports. SSH accepts only the operator's current public IPv4 address, and
the SSH host key was verified through Azure Run Command before connecting.
The macOS LaunchAgent `com.polyflow.azure.tunnel` maintains a private tunnel to
http://127.0.0.1:8002/dashboard#/nba while the laptop is online. Closing the
tunnel does not stop collection. A changed home/public IP requires updating
the single SSH allow rule; it does not interrupt the server's outbound feeds.

The `com.polyflow.paper.nba` local LaunchAgent is disabled to avoid a second
independent journal. Never re-enable it without first stopping cloud capture
and transferring the newest journal back. The older local dashboard is not the
authoritative source for newly recorded NBA results. The cloud dashboard's
general paper-trading pause/market-stream banner is separate from its NBA
**Recording health** panel; only the NBA collector is enabled on this host.

Run server diagnostics from `/opt/polyflow`:

```sh
sudo docker compose -f compose.production.yml --profile nba ps
sudo docker compose -f compose.production.yml exec -T nba python -m app.nba.worker --check
curl --fail http://127.0.0.1:8000/product/alpha/nba
sudo systemctl status polyflow-backup.timer
sudo journalctl -u polyflow-backup.service --no-pager -n 15
```

Model fitting and the unrelated high-volume market recorder remain off this
small host. The initial app was the CI-verified `5e47bd39828c01267701eb096399e304c08d7a50`
runtime. On December 5, the verified player-name fix in
`101050c7abe5edc4e1b8ff9b65724d879351243c` passed CI and was deployed; see
`NBA_NAME_MATCHING_2026-12-05.md`. Stakes, fees, model coefficients and the review
cohort are unchanged.

## Private backups and restore

`polyflow-backup.timer` runs daily at 10:00 UTC with up to five minutes of jitter
(4:00 a.m. Chicago in winter, 5:00 a.m. in summer), with missed-run catch-up.
The root-only job runs the separate `/opt/polyflow-backup-venv` Python environment
with `azure-identity` and `azure-storage-blob`, and the installed
`/usr/local/lib/polyflow/backup_nba_azure.py`.

The VM's managed identity has **Storage Blob Data Contributor** only on the
private `journal` container. Shared-key authentication and public blob access
are disabled; no SAS token or storage account key is used. Blob versioning and
soft deletion are not enabled so overwrites do not silently accumulate copies.

Each UTC weekday overwrites its own database dump (maximum 64 MiB). One
`sources-latest.tar.gz` holds the full cumulative source archive (maximum 4 GiB).
Together, the eight objects are bounded to 4,764,729,344 bytes, below 5 decimal GB.
The database is uploaded first: an oversized raw archive fails the job visibly
but does not prevent the journal backup. Logs report sizes and SHA-256 hashes.
An archive approaching 4 GiB still requires a retention/storage review within the
no-charge boundary; do not silently delete research evidence or buy capacity.

The original seven-copy design reached its 512 MiB archive cap on December 5;
the daily database dump still succeeded. The new layout avoids storing seven
copies of the same growing raw history. Only after the cumulative archive uploads
successfully are the seven specifically named legacy archive blobs removed.
All source files remain on the VM, including past comparison logs; no live journal
or original research files are deleted. The cumulative archive does not provide
seven versions of mutable metadata files. The seven database recovery points remain.

For recovery, use the VM identity to download the latest successful dump and
verify its SHA-256 against blob metadata. Restore with `pg_restore --exit-on-error`
into a new database before replacing any live database. Download/check the raw
archive too; matching `created_at` metadata identifies the latest dump and archive
from the same run. Older daily dumps normally use the newest cumulative archive;
verify that their referenced source files are present. A newer journal can exist
with an older archive if the archive stage failed.
Restore archives without worker state, temporary files or locks, fix ownership
to UID 10001, then verify exact frozen entries and bankroll totals before capture.
This protects against VM/disk loss, not deletion of the entire Azure subscription.

The first test downloaded both blobs, verified their hashes, inspected 2,777
source members, restored PostgreSQL into a disposable database, and matched all
24 frozen records to the pre-migration journal. The disposable database was
removed after validation. The collector recovered after a forced child-process
exit without altering paper results. A full VM reboot also recovered automatically:
the last pre-reboot collection was 01:26:56 UTC and fresh collection resumed at
01:28:58 UTC on December 4 (December 3 Chicago time). The two-minute interruption
is recorded honestly in continuity history; it was outside an entry window.
Both model totals remained identical and the private tunnel reconnected itself.
The free-sized host is suitable for this observed NBA workload, not heavy training
or the full market stream. These checks demonstrate recovery, not uninterrupted
uptime or protection from provider failures.

## Primary sources checked December 3, 2026

- Offer and free amounts: https://azure.microsoft.com/en-us/free/students/
- Eligibility and renewal: https://learn.microsoft.com/en-us/azure/education-hub/about-azure-for-students
- Spending limit and external-service exceptions: https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/spending-limit
