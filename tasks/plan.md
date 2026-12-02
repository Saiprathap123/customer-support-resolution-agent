# Current plan: provider contracts, then deterministic eligibility/proposals

Current commit group: implement ADR 0011 with exact synthetic-policy boundaries, pure
typed eligibility, fresh scoped evidence, replayable run/proposal persistence, signed
HTTP tests, walkthrough and branch CI. Reviewer decisions/expiry, reservation/execution
and recovery follow. No PR is opened for this slice. Checkpoint review will batch it
with the provider foundation once the workflow is ready for meaningful review.

2026-12-02: ticket PR #7 merged. User requests small tested commits, batched PRs and CI
on feature-branch pushes. Continue on feat/deterministic-resolution without opening a
provider-only PR. Follow ADR 0010 for independently durable synthetic provider HTTP
services and typed clients. Next commit group implements deterministic eligibility and
proposals; a broader workflow checkpoint will receive a reviewed batch PR.

Provider slices: strict contracts and SQLite provider ledger; fault-configurable local
HTTP simulator and no-retry client; bootstrap/packaging/docs; full local and branch CI.
No business refund execution, real-account grant, external credentials or LLM is added.

## Completed ticket API plan (historical)

2026-12-02: ownership PR #6 merged. The ticket slice follows ADR 0009: reuse shared
authenticated dependencies, enforce database ownership and role boundaries, create an
open ticket plus redacted audit evidence atomically, and provide bounded scoped list
and detail endpoints. Validate with real PostgreSQL and signed-token HTTP tests, then
full regression, package checks, independent review and a PR. No migration, dependency,
provider call, automatic user binding or financial operation is introduced.

Next milestone: configurable provider mocks, then eligibility and proposals.

## Completed identity/ownership plan (historical)

2026-12-02: seed PR #4 and Auth0 PR #5 merged. Hosted login was manually demonstrated
by the user. The current feature follows ADR 0008: explicit one-tenant/role identity
bindings, database-enforced customer correspondence, fresh service authorization,
protected context/order reads, and operator provisioning with atomic audit evidence.

Ordered slices: schema/services with real PostgreSQL tests; HTTP/CLI with offline signed
JWT tests; documentation and full regression; independent review and CI. No real-user
membership or elevated role is granted automatically. The user's next hands-on exercise
is previewing and applying their own customer binding using the ownership walkthrough.

Acceptance and threat boundaries: docs/decisions/0008-identity-ownership.md.
Next feature: ticket creation/inspection using these same authorization controls.

## Completed seed-data plan (historical)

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
