# ADR 0005: Deterministic Faker records and non-destructive seeding

Status: accepted Faker choice; implemented seed design, 2026-12-01.

## Context

The prototype needs realistic, reproducible facts before authentication and resolution
services. Live scraping cannot establish controlled payment/return relationships and
would make repeat runs depend on a changing website.

## Decision

Use Faker for fictional customer names, explicit fictional product descriptions/prices,
reserved test contacts, and eight controlled business scenarios. The fixture has one
synthetic tenant, a fixed UTC epoch, deterministic UUIDs and a locally seeded generator.
No external data import, network call or real-person record is required.

Separate record generation, database persistence and CLI handling. Preview is the default;
`--apply` explicitly writes through one transaction. Serialize concurrent seed runs with
a transaction-scoped advisory lock and skip existing rows. Reject cross-tenant ID collisions
and fail/roll back on natural-key conflicts. Do not reset edited records or create financial
execution history. The lock is for this command only, not a financial execution mechanism.

## Alternatives and consequences

- Scraping remains an option for a later licensed product catalog import, but adds no
  value for controlled customer/payment/return states. FakeStoreAPI returned 403 during
  source evaluation and is not a runtime dependency.
- Fresh random rows on each run would make demonstrations and ownership tests unstable.
- Upserting updates would overwrite operator changes and potentially reset workflow state.
- Faker upgrades may alter names despite a fixed seed; review the locked version change
  and preserve existing database records.
- These fixtures express intended cases. Financial decisions still need their own
  deterministic implementation and tests.

Reference: https://faker.readthedocs.io/en/master/

## Verification

54 local tests pass. Manual application inserted 63 records, then inserted 0 and
skipped 63 on the next run. Source/wheel builds, installed-wheel preview, Ruff and
PostgreSQL rollback/concurrency checks pass. Independent review's configuration-file
error finding was reproduced with a real UTF-16 `.env` and fixed; no required findings
remain. GitHub CI passed for the reviewed code on 2026-12-01:
https://github.com/Saiprathap123/customer-support-resolution-agent/actions/runs/46616017752.
