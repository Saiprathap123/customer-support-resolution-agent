# Customer Support Resolution Agent

A planned support resolution product for an electronics retailer: investigate a case,
establish policy and transaction facts, propose a resolution, obtain human approval,
execute safely, and verify the outcome.

## Current status and scope

Engineering foundation plus database schema: typed configuration, a minimal FastAPI
application, PostgreSQL connection/readiness, 18 tenant-scoped application tables,
Alembic migrations, Faker-based synthetic seed data, local Compose, locked dependencies
and CI. Auth0 verification, explicit database access bindings, tenant/customer-scoped
order reads, ticket creation/inspection and a reviewer role guard are implemented.
Durable local HTTP provider mocks and typed clients are implemented independently.
Deterministic refund eligibility and replayable assessments with immutable proposals
are implemented. Human approval requests, independent reviewer decisions and current
approval validation are implemented. Reserved, idempotent mock-provider refund execution,
explicit reconciliation and bounded same-key retry are implemented. Verified ticket
synchronization with provider verification is implemented, together with workflow trace
correlation. Early Stage 2 includes a read-only typed tool harness, run budgets and a
bounded Groq structured-generation gateway with an explicit synthetic smoke command.
Scoped PostgreSQL policy retrieval with effective dates and content-bound citations is
implemented. A bounded LangChain agent now runs inside LangGraph for advisory analysis,
with an explicit deterministic proposal handoff and sealed source evidence;
durable phase checkpoints, explicit resume and optional redacted Langfuse export
are implemented. Financial decisions and execution remain deterministic.

The complete prototype targets one electronics retailer and INR, with synthetic records
and mock payment, shipping and ticketing providers. It will handle order status,
returned-item refunds and damaged-item escalation. All refunds require human approval.
The main interface will be a support-team console with a small customer form.

Exclude complex partial returns, chargebacks, fraud adjudication, voice/WhatsApp,
Shopify, MCP, real customer data and live financial operations. Real integrations and
deployment follow prototype validation. The financial workflow uses no LLM. The isolated
Stage 2 agent performs read tools and advisory analysis only; hosted execution is opt-in.
OpenTelemetry instrumentation is not connected. No keys are needed for backend tests.

Model gateway: `uv run --locked python -m scripts.smoke_model` previews offline;
add `--live` for one bounded fictional request using your local Groq key. See the
[gateway walkthrough](docs/model-gateway.md) for schemas, budget semantics and failures.
Policy evidence: `POST /tickets/{id}/policy-search` accepts keywords and returns scoped,
date-bound passages. See the [retrieval walkthrough](docs/policy-retrieval.md).
The [retrieval evaluation](docs/retrieval-evaluation.md) measures accuracy and consistency:
12/12 keyword cases and 2/8 natural questions pass on the frozen synthetic baseline.
Case evidence: `GET /tickets/{id}/investigation` returns recorded facts and a separate
shipping-provider observation. See the [investigation walkthrough](docs/case-investigation.md).
The first [LangChain + LangGraph analysis path](docs/first-agent.md) now uses those tools
for validated advisory recommendations. Hosted execution is opt-in (`AGENT_ENABLED=false`
by default). The [durable run and tracing walkthrough](docs/durable-agent-and-tracing.md)
explains restart recovery, optional Langfuse setup and dependency tradeoffs.
The separate [agent proposal command](docs/agent-proposal-handoff.md) creates a pending
refund proposal after fresh deterministic checks. Human approval remains a separate step.

The earlier untested implementation is preserved locally under ignored `.draft/initial-backend/`.
It is excluded from version control and build artifacts; adoption requires review/tests.

## Architecture

FastAPI validates requests; deterministic services enforce ownership, business
rules and execution. PostgreSQL stores business facts, approvals, refund operations
and audit events. Provider adapters use mocks. PostgreSQL lexical retrieval supplies
policy evidence. LangChain handles the bounded model/tool loop inside LangGraph;
deterministic services retain financial enforcement.

Amounts use integer minor units. The agreed synthetic policy is full-order INR refunds,
return requested within 30 days of delivery, received and inspection passed, a INR 10,000
execution cap and 24-hour human approval. See the decision record for complete conditions.

## Local setup

Prerequisites: Git, uv 0.8.14 (the CI tool version), and Docker with a running Linux
container engine. uv installs Python 3.12 using `.python-version` when necessary.

```powershell
git clone https://github.com/Saiprathap123/customer-support-resolution-agent.git
cd customer-support-resolution-agent
Copy-Item .env.example .env
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

On macOS/Linux, use `cp .env.example .env`; the remaining commands are the same.
Keep the sample database credentials local. If changing the database name, port or
credentials, update both Compose variables and `DATABASE_URL` in `.env`. PostgreSQL
initialization variables apply only when the data volume is first initialized.
The default host port is 55432 to avoid a Windows restriction encountered on 5432;
the container still uses PostgreSQL's port 5432 internally.

API documentation: <http://127.0.0.1:8000/docs>.

- `GET /health`: process liveness; succeeds even if PostgreSQL is unavailable.
- `GET /ready`: executes a database query; returns 503 with `DATABASE_UNAVAILABLE` if
  PostgreSQL cannot be reached. It does not yet validate schema/migration readiness.
- Both endpoints are intentionally unauthenticated and reveal no business data.
- `GET /auth/me`: verified subject and issuer only. Requires a custom-API access token;
  returns 503 when Auth0 is unconfigured. Login alone grants no business permissions.
- `GET /auth/access`: your explicit database role/tenant/customer binding; unprovisioned
  or disabled users receive 403.
- `GET /orders/{order_id}`: customer's own order or staff's tenant order. Missing and
  inaccessible orders both return 404. Requires an enabled database access binding.
- `POST /tickets`: customer/support creation for a permitted order; commits a redacted
  audit event with the ticket. Returns 201; no refund or provider call is initiated.
- `GET /tickets` and `GET /tickets/{ticket_id}`: scoped, bounded list and inspection.
  See the [ticket walkthrough](docs/ticket-api-walkthrough.md) for the hands-on exercise,
  role matrix, filters, validation and non-idempotent POST retry limits.
- `GET /tickets/{ticket_id}/eligibility`: current deterministic eligibility, read-only.
- `POST /tickets/{ticket_id}/assessments`: replayable workflow/proposal creation with
  a request UUID. `GET /workflow-runs/{id}` and `GET /proposals/{id}` inspect scoped history.
  See the [eligibility walkthrough](docs/eligibility-walkthrough.md). No approval, fund
  reservation or provider call is performed by these endpoints.
- `POST /proposals/{id}/approval-requests`: request an exact proposal's review; replay
  keeps the original request's 24-hour deadline.
- `GET /approvals`: reviewer queue. `GET /approvals/{id}`: scoped recorded decision.
- `POST /approvals/{id}/decision`: an independent reviewer approves/rejects the displayed
  hash. `GET /approvals/{id}/validation`: checks current usability, including expiry,
  reviewer authority and fresh financial evidence. It grants no lasting execution permit.
  See the [two-identity approval exercise](docs/approval-walkthrough.md).
- `POST /proposals/{id}/refund-operations`: execute an exact approved proposal;
  replay inspects the existing operation without another payment write.
- `GET /refund-operations/{id}`: scoped financial status. POST its `/reconcile` path
  to look up the original key, or `/retry` to explicitly request lookup-first, same-key
  redispatch with fresh authorization. Unconfirmed operations return 202 and retain funds.
  See the [refund recovery exercise](docs/refund-execution-walkthrough.md).
- `POST /refund-operations/{id}/sync-ticket`: independently update and verify the
  external ticket after confirmed refund success, then complete the case. Failed sync
  returns 202 and can be retried without repeating payment. See the
  [AI transition and account setup](docs/ai-transition.md).

Stop PostgreSQL with `docker compose stop postgres`; data is retained in its named volume.

Configuration comes from environment variables and `.env`. Database and Langfuse secrets
are redacted in settings representations. Langfuse export is optional and disabled by
default; test it with your own project using the synthetic trace command. Request logs
include generated request
IDs, HTTP method, status and timing, not request bodies or authorization headers.
The application disables Uvicorn access logging to avoid recording OAuth callback
codes in query strings.

Auth0 is optional for foundation checks. To enable it, configure `AUTH0_DOMAIN` and
`AUTH0_AUDIENCE` together, plus a public SPA `AUTH0_CLIENT_ID` for Swagger login. Follow
the [authentication walkthrough](docs/authentication-walkthrough.md) for the dashboard
setup, manual login check, code responsibilities and security boundaries. No client
secret is needed. Token tests require no hosted Auth0 account or network access.
Follow the [ownership walkthrough](docs/ownership-walkthrough.md) to explicitly bind
your login to a synthetic customer, prove isolation and inspect the implementation.
The local operator command previews by default and commits only with `--apply`.
The [mock-provider walkthrough](docs/mock-providers-walkthrough.md) explains the separate
loopback simulator, explicit bootstrap, configurable failures and restart recovery. It
needs no new keys. Investigation, refund execution/recovery and ticket synchronization
use these mock provider adapters.

## Checks and tests

```powershell
uv run --locked ruff format --check app mock_services scripts tests migrations pyproject.toml
uv run --locked ruff check app mock_services scripts tests migrations pyproject.toml
uv run --locked pytest tests/unit -q
# Once only: create the separate test database, not the application database.
docker compose exec -T postgres createdb -U support support_test
$env:TEST_DATABASE_URL = "postgresql+psycopg://support:support-local-only@127.0.0.1:55432/support_test"
uv run --locked pytest tests/integration -q
docker compose --env-file .env.example config --quiet
uv build --no-sources
```

For macOS/Linux, set `TEST_DATABASE_URL` using `export TEST_DATABASE_URL='...'`.
Database tests create isolated UUID-named schemas within the separate test database,
exercise migration round trips/constraints and remove only those schemas afterward.
PostgreSQL tests skip locally when `TEST_DATABASE_URL` is unset; CI supplies it and
starts its own PostgreSQL service. Unit tests require no running database or model calls.

The workflow runs formatting, lint, unit tests, migrations/model-drift checks, real
PostgreSQL constraint tests, Compose validation, builds and a wheel import on pull requests
and pushes to `main` and `feat/**`. Small tested commits are pushed for CI; PRs are
batched at workflow checkpoints. This is CI; there is no deployment target or CD rollout yet.

## Migrations and seed data

```powershell
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked alembic check
```

See the [database walkthrough](docs/database-walkthrough.md) for tables, constraints,
test isolation and command explanations. Migration files ship in the repository and
source distribution; run them from the repository/source root. Downgrading to `base`
removes application tables and their data; round-trip tests use isolated schemas only.

Preview the fictional dataset without connecting to a database, then explicitly apply:

```powershell
uv run --locked python -m scripts.seed_data --preview
uv run --locked python -m scripts.seed_data --apply
```

The default without flags is preview. The initial fixture contains 63 records: three
customers, six fictional products, eight orders/items/payments/deliveries/tickets,
six returns and three policy documents with five sections. Reruns preserve existing
rows and report inserted/skipped counts; no reset/delete operation is provided.
Dates are anchored at 2026-12-01 12:00 UTC and do not move forward on reruns. Faker uses
a local fixed seed and the locked dependency version. No scraping or model calls occur.
See the [seed walkthrough](docs/seed-data-walkthrough.md) for scenarios and limitations.

Auth0 token verification and explicit database role/ownership bindings are implemented;
follow the walkthroughs above to connect your login. Frontend framework selection remains
deferred; FastAPI continues to own the business API.

## Planning documents

- [Original project plan](customer-support-resolution-agent-plan.md)
- [Product blueprint and acceptance scenarios](docs/product-blueprint.md)
- [Architecture proposal and database walkthrough](docs/architecture.md)
- [Milestone backlog and collaboration process](docs/backlog.md)
- [Confirmed interface decision](docs/decisions/0001-support-console.md)
- [Accepted synthetic refund policy](docs/decisions/0002-synthetic-refund-policy.md)
- [Foundation choices and walkthrough](docs/decisions/0003-engineering-foundation.md)
- [Database schema decisions](docs/decisions/0004-business-schema.md)
- [Synthetic data decisions](docs/decisions/0005-synthetic-seed-data.md)
- [Auth0 selection](docs/decisions/0006-auth0-selection.md)

The original plan is preserved. The blueprint records subsequent scope decisions and
explicit Stage 1 instructions. Architecture items marked proposed remain open for
discussion; writing them down does not establish approval.

No model provider key is needed to build or test the deterministic Stage 1 workflow.
