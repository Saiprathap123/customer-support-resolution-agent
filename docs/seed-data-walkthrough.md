# Synthetic seed data walkthrough

## What this feature does

Populate the application database with fictional business facts for manual development
and later workflow tests. Migrations create the structure; seeding inserts examples.
This command does not resolve tickets, calculate eligibility or move money.

## Files and responsibilities

| File | Why it exists |
| --- | --- |
| app/db/demo_data.py | Fixed scenarios, policy text, catalog and Faker customer generation |
| app/db/seed.py | Transactional insertion, seed-run serialization and existing-row preservation |
| scripts/seed_data.py | Local CLI preview/apply, structured summaries and redacted failures |
| tests/unit/test_demo_data.py | Verifies stable records, amounts, ownership and scenario facts |
| tests/unit/test_seed_command.py | Verifies preview independence and redacted command errors |
| tests/integration/test_seed.py | Proves persistence, rerun safety, rollback and concurrent behavior |

Faker generates names using `en_IN` and a local seeded generator. Contacts use reserved
`example.test` addresses. The six product names and INR prices are fictional, and all
payment/shipping references start with `synthetic_`. No real shoppers or scraped records
are used. No live provider, model or Auth0 account is contacted or created.

## Scenarios

| Slug | Fictional facts | Purpose for the next services |
| --- | --- | --- |
| eligible_refund | Headphones, INR 2,499, payment captured, return received and passed | Eligible-input baseline |
| return_in_transit | Keyboard return not yet received | Block pending receipt |
| inspection_failed | Two sets of earbuds; received return failed inspection | Block inspection failure |
| late_return | Mouse return requested 31 days after delivery | Enforce return window |
| above_cap | Speaker, INR 14,999, otherwise normal return facts | Escalate above execution cap |
| payment_pending | Monitor delivered/returned but payment still pending | Handle inconsistent external payment evidence safely |
| order_in_transit | Headphones shipped, no confirmed delivery or return | Order-status path |
| damaged_missing_evidence | Monitor damage complaint without photos or a return | Collect missing evidence and review |

These labels are fixture intentions, not results from an implemented eligibility engine.
The pending-payment case intentionally models a discrepancy to investigate. It must
not be treated as confirmation of captured funds merely because the order was delivered.

## Preview and apply

```powershell
uv run --locked python -m scripts.seed_data --preview
```

This prints tenant identity, row counts and stable scenario/order/ticket/customer IDs.
It needs neither `.env` nor a database connection. Omitting flags also previews.

To insert records into the development database configured by `.env`:

```powershell
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
```

The first run on an empty migrated database reports 63 inserted and 0 skipped. A second
run reports 0 inserted and 63 skipped. Preview output describes the original fixture,
not current database contents. Query the database when inspecting subsequent changes.

## Why repeated runs are safe

- Namespace-derived UUIDs identify records consistently.
- All writes occur in one transaction. A conflict rolls back the attempt, leaving
  previously committed records intact.
- A transaction-level PostgreSQL advisory lock serializes seed commands, with a five-second
  lock wait limit. This lock does not authorize or coordinate financial execution.
- Existing records are skipped, not reset. Changed customer names, ticket status and
  other experiment state survive reruns.
- A seed ID found under another tenant raises a conflict. A natural-key collision
  under a different ID raises a database error; neither is silently overwritten.
- There is no reset, delete or force-update option.

Run the command only against development/test databases. The CLI accepts the application's
development/test configuration, but the database URL remains the operator's responsibility.
Errors do not print connection credentials or raw row values. Save `.env` as UTF-8;
unreadable configuration produces the same redacted settings error as invalid values.
Exit codes: 0 for success/preview, 1 when database completion cannot be confirmed, 2 for
invalid/unreadable settings or arguments. A lost connection during commit can leave the
outcome uncertain; rerunning checks the stable IDs and safely inserts only missing rows.

## Dates, identities and limits

Fixture timestamps are fixed at 2026-12-01 12:00 UTC. Delivery/return dates are explicit
offsets from that point. `created_at` records fixture ingestion, not the original purchase
time. Rerunning does not silently age or refresh records.

`demo:customer:1` through `demo:customer:3` are placeholder authentication subjects, not
tokens or real Auth0 users. The [ownership walkthrough](ownership-walkthrough.md) describes
explicit local provisioning; never grant ownership by matching a submitted email alone.

No workflow runs, proposals, approvals, refund operations or audit events are seeded.
The command preserves modified rows, so rerunning does not guarantee every scenario
still matches the original fixture. Faker reproducibility depends on the committed lock.

Tests use temporary schemas inside the separate PostgreSQL test database. The rollback
test uses a real unique-constraint conflict, and the concurrency test uses two independent
seed transactions. They do not delete or reset the developer's application dataset.
