# Identity/ownership feature tasks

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
