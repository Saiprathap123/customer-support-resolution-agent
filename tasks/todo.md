# Deterministic resolution branch tasks

- [x] Adopt small tested commits, batched PRs and feature-branch CI.
- [x] Provider contracts and independent stable-key/balance-safe ledger.
- [x] Configurable payment/shipping/ticketing HTTP mocks and typed no-retry client.
- [x] Explicit provider bootstrap, packaging and walkthrough.
- [x] Full provider regression/build checks, independent review and branch CI (234 tests;
      verified commit 21e8c3d, run 46833918154). No provider-only PR opened.
- [x] Pure deterministic policy, amount calculation and boundary reason codes.
- [x] Fresh scoped facts, replayable runs/proposals and atomic audit evidence.
- [x] Signed-token HTTP preview/assessment/history and manual walkthrough.
- [x] Eligibility regression/build checks, independent review and branch CI (284 tests;
      verified commit 53b96a0, run 46842232204). No slice-only PR opened.
- [x] Reviewer request/decision/validation services, fixed request expiry and separate identities.
- [x] Approval API, immutable decision replay, stale/expired conflict persistence and walkthrough.
- [x] Approval full regression/build, independent review and branch CI (323 tests;
      verified commit 093886e, run 46892966099). No approval-only PR opened.
- [x] Safe reservation/settlement, stable keys, bounded dispatch history and crash recovery.
- [x] Scoped execution/inspection/reconciliation/retry APIs and manual walkthrough.
- [x] Refund full regression/build, independent service review and branch CI (360 tests;
      verified commit 51cb24c, run 46903455002). No refund-only PR opened.
- [x] Verified ticket synchronization, independent retry and case completion.
- [x] Stable redacted workflow trace context and scoped trace-ID inspection.
- [x] Early Stage 2 read-tool harness, injected identity and conservative run budgets.
- [x] Transition full regression, focused static review and CI (379 tests;
      verified commit 69a7941, run 47044112252). Real keys remain local; no live inference yet.
- [x] Groq gateway with typed outputs, bounded async I/O, conservative usage/cost reservations.
- [x] Offline preview and explicit one-call synthetic smoke; first live classification verified.
- [x] Gateway regression, static review, packaging and CI (428 tests;
      verified commit 3e3bd7e, run 47049643994). One synthetic live call passed (169 input/26 output tokens).
- [ ] Next batch: frozen evaluations, policy retrieval, one LangGraph agent and tracing.
- [ ] Reviewed batch PR at the broader workflow checkpoint.

## Completed ticket API feature tasks

- [x] Reuse authentication/session dependencies across route modules.
- [x] Typed create/query/detail/page contracts and deterministic ticket services.
- [x] Owned creation, scoped list/detail, reviewer write denial and atomic audit evidence.
- [x] Signed-token HTTP tests, input redaction and safe read/unsafe write retry semantics.
- [x] Ticket walkthrough and current-scope documentation.
- [x] Full regression/build checks, independent review and CI (184 tests; run 46828301392).
- [x] Publish PR #7 and hands-on ticket exercise.

## Completed identity/ownership feature tasks

- [x] Explicit binding schema, migration and tenant/customer/role constraints.
- [x] Fresh identity resolution, scoped order service and reviewer guard.
- [x] Local preview/apply provisioning with atomic append-only audit evidence.
- [x] Authenticated context/order HTTP routes; verify tokens before database sessions.
- [x] PostgreSQL and signed-token HTTP tests; migration rollback protects audit evidence.
- [x] Ownership walkthrough and documentation reflect the implemented scope.
- [x] Independent review and CI verification (139 tests; run 46823674954).
- [x] Publish PR #6 for user review and customer-binding exercise.

## Completed seed-data feature tasks

- [x] Slice 1: deterministic records
  - Acceptance: stable IDs/UTC dates, fictional customer contacts, coherent amounts,
    ownership and eight explicit complaint scenarios.
  - Verification: focused unit tests, Ruff and a reviewed feature commit.
  - Files: app/db/demo_data.py, tests/unit/test_demo_data.py, dependency lock.
- [x] Checkpoint: record generation passes independently of PostgreSQL.
- [x] Slice 2: transactional database seeding
  - Acceptance: atomic insertion, safe reruns, concurrent serialization, preservation
    of existing rows and rejection of cross-tenant identity collisions.
  - Verification: real PostgreSQL integration tests, including constraint-failure rollback.
  - Dependencies: slice 1. Files: app/db/seed.py, tests/integration/test_seed.py.
- [x] Checkpoint: complete dataset persists and reruns safely in an isolated schema.
- [x] Slice 3: command and delivery
  - Acceptance: documented module command, useful redacted errors, preview support,
    packaging and CI include the seed entry point.
  - Verification: CLI tests, full regression suite, build/install and manual seed twice.
  - Dependencies: slice 2. Files: scripts/seed_data.py, pyproject.toml, CI, README, seed guide.
- [x] Final checkpoint: PR targets main, CI passes and walkthrough is ready for user review.
