# Implementation plan: deterministic synthetic seed data

Source: docs/product-blueprint.md, docs/backlog.md and the user's approved Faker choice.

## Scope and decisions

Implement the eight previously discussed cases using generated fictional customers,
an explicit fictional electronics catalog, linked transactions and versioned policy text.
Faker is approved; Auth0 is selected for a later authentication feature. Frontend framework
selection is deferred. FastAPI remains the business backend.

- Fixed UTC fixture epoch and namespace-derived UUIDs; no live website or model calls.
- Local Faker instance with a fixed seed; reserved example.test email addresses.
- Business states, monetary values and complaints are explicit, not random.
- Insert missing records transactionally, preserve existing rows, and reject identity
  collisions across tenants. Serialize seed runs with a transaction-level advisory lock.
- No workflow runs, approvals, financial operations or audit events are fabricated.
- No reset/delete option; no schema changes or auth integration in this feature.

## Ordered slices

1. Build deterministic linked records and prove their amounts, ownership, dates and
   scenarios in unit tests.
2. Add a transactional seeder and real PostgreSQL tests for repeat runs, concurrent
   runs, preservation and rollback on a genuine constraint failure.
3. Add the runnable seed command, CLI tests, documentation and CI/build integration.

Each slice runs focused tests before committing. Full regression tests and package
verification gate the final PR, which targets main and remains open for user review.

## Acceptance

The command creates synthetic customers, products, orders/items, payments, deliveries,
returns, tickets and versioned policies/chunks. Repeating it does not duplicate or
overwrite records. A conflict rolls back the entire attempt. It needs no internet
access once dependencies are installed. Tests run in isolated PostgreSQL schemas.

## Risks and limits

Fixed fixture timestamps do not follow the current date. Expected scenarios describe
inputs for future eligibility services; this feature does not execute those decisions.
Faker output is reproducible with the committed dependency lock, not across arbitrary
Faker upgrades. Existing rows are retained, so a deliberately modified dataset may no
longer match its initial scenario descriptions. Demonstration identity subjects are not
Auth0 accounts or authentication credentials.

The user approved Faker and Auth0 on 2026-12-01 after reviewing the sample-data outline.
Next milestone: discuss role permissions and implement Auth0, separately from seeds.
