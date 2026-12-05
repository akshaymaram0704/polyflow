# Validation record

Local environment: macOS arm64, Python 3.12.0, Node.js v22.12.0.

| Check | Result |
|---|---|
| Original baseline tests | 38 passed, 16.88 s |
| Expanded suite | 94 passed, 1 skipped |
| PostgreSQL test locally | Skipped: isolated PostgreSQL service unavailable; CI service configured |
| JavaScript API contract | 3 passed |
| Real browser integration | Passed real API rendering, failure, empty response, retry, paper controls and mobile; no JS errors |
| Live public-data pipeline | Passed twice; 9 markets, 5 wallets, scores persisted and real rows rendered |
| Read-only historical capture | 30 wallets, 8,247 closed-position rows; manifest/hash saved |
| Strict historical evaluation | Completed; zero usable past snapshots; insufficient data; no positive EV established |
| Ruff lint and format | Passed |
| Alembic upgrade/schema check | Passed on fresh SQLite; no schema drift |
| Alembic downgrade/re-upgrade | Passed on fresh test database |
| Git whitespace check | Passed |
| Local Docker build | Not run: Docker unavailable on host; existing CI job retained |

The first integration run exposed an async ORM rollback/expired-attribute bug in the
new paper executor. It was corrected and duplicate/retry tests pass. Enabling
SQLite foreign keys did not introduce fixture or ingestion failures.

New tests cover sample eligibility, lucky/losing/steady/volatile histories,
capital scale invariance, same-market spam, zero/tiny/invalid capital, extreme
returns, known-at/event-time leakage, cumulative revisions, recency, API source
provenance, unsupported windows, no synthetic skill, operator authorization,
portfolio controls, finite book depth, fee-inclusive budgets, invalid/future/stale
quotes, spread/price moves, no shorting, cross-leader market/category limits,
copyability sample limits, exact duplicate signals, concurrent requests, stale
signals, emergency pause, fee unavailability, leader reversal, partial fills,
read-timeout retry, shared follower depth consumption, explicit idempotent
settlement, lifecycle transitions, cache expiry and WebSocket nested updates.

Changes to original execution tests reflect the intentional retirement of the
unsafe recommendation-to-live-order path: it now returns disabled/zero orders,
while new server-copy tests verify actual paper cash and fill behavior.

The optional browser test requires `pip install playwright` and
`python -m playwright install chromium`, plus a running seeded API. Run:

```bash
python tests/frontend/browser_check.py --url http://127.0.0.1:8743 --output work/ui-check
```

Screenshots supplied with the output show the existing PolyFlow design with the
new evidence table and paper settings. Synthetic tests only verify software; they
do not validate historical skill persistence or real fill performance.
