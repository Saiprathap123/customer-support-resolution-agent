# Current plan: finish the resolution path, then ship one traced agent

## Implemented batch: durable analysis and optional Langfuse export (2026-12-04)

Follow ADR 0020. Add scoped run/checkpoint schema and migration; restore typed graph
state and durable budgets; fence concurrent execution and stop uncertain model replay.
Add explicit start/inspect/resume APIs and connect proposal creation to durable runs.
Implement redacted OTLP/HTTP JSON tracing with failure isolation. Test restart at phase
boundaries, stale evidence, revocation, competing resumes, budget preservation and
telemetry failures; document dependency tradeoffs, run full CI and push tested commits.
Local checks: 296 unit tests pass; focused checkpoint, handoff, API and schema tests pass,
including a separate Python process resuming validation with zero repeated model calls.
Full branch CI is the final gate. Live Langfuse dashboard visibility is a user-run
synthetic smoke check; credentials are optional and no hosted call is made by CI.

## Completed implementation: deterministic agent-to-proposal handoff (2026-12-04)

Implement ADR 0019: explicit server-owned analysis command, per-binding request replay,
final serializable snapshot/citation checks, atomic proposal/source/audit persistence
and scoped evidence inspection. Test stale facts, policy changes, revocation, tampering,
concurrency and rollback. Review, commit/push and verify CI on the existing branch.
Human approval and financial execution remain separate. Local verification: 289 unit
tests and 18 handoff/API tests pass; the 14 existing framework analysis tests also pass.
Removing the financial snapshot comparison in an isolated process makes the payment
reference regression fail, confirming that test detects a weakened guard. Static review
of d9ba07b found no required findings. Full CI results are linked from the commit.
No checkpoints or hosted tracing in this slice; those are the next milestones.

## Completed slice: first LangChain/LangGraph analysis path (2026-12-03)

User explicitly selects both frameworks and requests faster development. Follow ADR 0018:
LangGraph coordinates a LangChain create_agent loop over the existing bounded gateway
and scoped read tools. Implement an opt-in analysis API, explicit synthetic-text export
boundary, shared budgets and final repeatable-read validation. Verify real framework
integration with fake HTTP responses, query-hint coverage and adversarial cases; run full
CI, review, commit/push without another small PR. This advisory slice does not complete
durable checkpoints, approval handoff or hosted trace export.

## Completed slice: case investigation (2026-12-03)

Implement ADR 0017: scoped single-statement recorded facts, separate mock shipping GET
outside DB transactions, fresh authorization/snapshot after HTTP, typed uncertainty and
conflicts, API and harness tool. Verify ownership/revocation, malformed provider facts,
record limits, snapshot races and no business writes; document, review and push the
existing branch. Next graph milestone combines query building with the first LangGraph
baseline rather than introducing another agent framework or broad gateway abstraction.

## Completed slice: retrieval evaluation (2026-12-03)

User explicitly requires accuracy, repeatability and domain guardrails before agent rollout.
Freeze a small synthetic keyword/natural-question corpus with independent required/relevant
section labels and development/validation splits. Score required-section recall, relevant
precision, reciprocal rank, full-case correctness and ordered citation repeatability.
Run against migrated PostgreSQL in a temporary, rolled-back schema using TEST_DATABASE_URL;
never use application credentials, hosted models or development records. Fail safety,
citation, consistency and keyword-contract regressions in CI; report natural-language
misses honestly as a baseline rather than relabeling them or changing search in this slice.
Validate scoring with deliberately wrong results, then run the real corpus, document
results and limitations, review, commit and push the existing branch without a new PR.

## Broader batch

2026-12-03: user requests faster progress toward AI, harness and observability and chooses
a free hosted model endpoint. Work in coherent batches on the existing feature branch;
keep tested commits and batch PRs. Financial enforcement remains deterministic.

1. Complete the refund-to-ticket path: stable ticket-update intent, independent retry,
   verified provider status and atomic workflow completion. No second payment write.
2. Add deterministic workflow trace context/IDs and minimal Langfuse linkage. Keep
   observability failures outside the financial transaction/audit authority boundary.
3. Close remaining Stage 1 investigation/read-path gaps; verify one complete manual
   refund resolution and recovery path through the APIs.
4. Stage 2: frozen synthetic evaluation cases, scoped typed read/proposal tools, small
   harness (allowlist, step/time/token budgets, validation and bounded safe retries),
   versioned/effective-date policy retrieval, then one LangGraph agent and tracing.
5. Live synthetic smoke test on the chosen free endpoint; tests/CI use recorded or fake
   model responses. User creates the provider account/key locally. No real customer data.

Defer UI polish, specialist agents, generic plugin frameworks, model routing/fallback
systems, background workers and dashboards until the first agent path works. Do not
drop ownership/approval checks, financial idempotency or evidence validation for speed.

Acceptance for this batch: externally verified ticket resolution after confirmed refund,
ticket failure/retry never issues another refund, run trace IDs are stable and redacted,
tests pass and setup instructions identify the user's account work.

## Earlier implementation plan (historical)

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
