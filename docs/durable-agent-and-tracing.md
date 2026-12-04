# Durable runs and optional Langfuse tracing

LangGraph now saves the outer investigation, eligibility, agent and validation phases
in PostgreSQL. A fresh process can resume saved work without repeating a completed
model phase. Financial proposal creation, approval and execution remain separate.

Apply the new migration, then restart the API:

```powershell
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

With `AGENT_ENABLED=true` and an authorized customer/support login in `/docs`:

1. POST `/tickets/{ticket_id}/agent-runs` with `{"request_id":"your-generated-uuid"}`.
   This synchronous command returns the durable run ID, status, trace ID and result.
2. GET `/agent-runs/{run_id}` to inspect saved progress/result. Inspection works even
   with agent execution disabled and always checks current ticket ownership/tenant.
3. POST `/agent-runs/{run_id}/resume` with no body or `{}`. Only the initiating identity's
   current customer/support binding can resume. The server chooses all checkpoint IDs.
4. Repeat the original ticket's `/agent-proposals` command with the **same request UUID**
   to create its deterministically rechecked proposal from the saved analysis. This
   endpoint now uses durable runs automatically; existing saved proposals replay normally.
   The proposal's workflow trace ID links to the source analysis trace.

If proposal creation returns `HANDOFF_RETRY`, retry the same UUID. If it reports
`HANDOFF_EVIDENCE_CHANGED`, inspect the changed facts before starting a new request UUID:
the original completed analysis is historical and will not be silently regenerated.

Current authorization, case facts, policy references and financial evidence are rechecked.
A saved recommendation is historical evidence, not current permission to refund.
Cached completed analyses consume no new model calls. Native checkpoints and pending
writes contain plain JSON; typed state is restored explicitly, with no pickle or arbitrary
Python constructor loading. Checkpoint contents include confidential case facts and
must receive the same database access controls/backups as tickets.

Recovery is deliberately conservative:

- A 180-second fenced lease prevents competing workers from committing to one run.
  After a hard crash, wait for lease expiry before resume; busy attempts return retryable 409.
- Budget steps and conservative model reservations are journaled before operations.
  Resume preserves them; it does not grant a fresh token/cost budget. Active elapsed
  time is recorded at budget changes; downtime is excluded. Runs expire after 24 hours.
- The whole bounded LangChain loop is one durable model phase. A crash during an
  uncertain model phase returns `MODEL_OUTCOME_UNCERTAIN` on recovery. There is no
  automatic replay of a possibly consumed model request. An explicit new request UUID
  starts a separate analysis and can consume new quota.
- A saved phase result/pending write lets validation continue without another model call.
  Graph, package, prompt, model/rate or budget configuration changes block unfinished runs
  rather than silently interpreting incompatible checkpoints.
- No background scheduler, automatic restart, mid-model-call continuation, approval
  interrupt inside the graph or checkpoint cleanup job is added. Resume is an explicit API
  operation. Analysis expiry does not delete checkpoint data; retention needs an operator policy.

The pinned LangGraph version emits a warning when explicitly overriding inherited durability
for its non-persisted inner LangChain loop. Outer checkpoints use synchronous durability;
the inner loop intentionally has none. Regression tests verify these actual framework paths.

## Langfuse setup and what it receives

Tracing is off by default. A trace ID alone does not mean a trace was exported.
Create a Langfuse project and put its keys in ignored `.env`:

```dotenv
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=your_project_public_key
LANGFUSE_SECRET_KEY=your_project_secret_key
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

Choose the correct region's origin (for example `https://us.cloud.langfuse.com`) or your
local self-hosted HTTP origin. No keys belong in `.env.example` or chat. To test manually:

```powershell
uv run --locked python -m scripts.smoke_trace
uv run --locked python -m scripts.smoke_trace --live
```

Preview uses no settings/network. Live sends one synthetic trace, reports HTTP acceptance
and its trace ID; confirm it appears in your own dashboard. It calls no model or payment
provider. Automated tests use HTTP fakes, not hosted Langfuse or Groq accounts.

The exporter sends bounded completed OTLP/HTTP JSON spans for analysis phases, policy
retrieval, model generations and validation. Children share the run trace ID and carry
timings, IDs, citation/prompt hashes, reason codes, token counts and estimated costs.
It excludes complaint/policy/prompt text, customer profiles, credentials, amounts,
payment references and private reasoning. LangSmith auto-export stays disabled.

Export uses Basic Auth, the v4 ingestion header, no redirects/environment proxies, an
overall two-second deadline and bounded acknowledgements. Timeouts, partial rejection
and provider failures produce a redacted warning and do not alter business results.
There is no durable telemetry outbox/retry, so crash/outage traces can be incomplete.
Audit events remain separate and mandatory. Tracing can be disabled without changing
the financial or checkpoint path. No global OpenTelemetry SDK, collector or automatic
application instrumentation is installed.

Transport and attribute mapping follow the [current Langfuse OTLP documentation](https://langfuse.com/integrations/native/opentelemetry).
The retired `/api/public/ingestion` trace endpoint is not used.

## Are these dependencies worth keeping?

The product can work without any agent framework or tracing vendor.

| Component | What this project uses | Cost/tradeoff | Alternative |
| --- | --- | --- | --- |
| LangChain | Typed model/tool loop through our bounded adapter | Adapter and framework upgrades; modest benefit with one tool | Maintain the small loop ourselves |
| LangGraph | Phase scheduling, native checkpoints and pending-write recovery | Checkpoint compatibility and a scoped SQL adapter to maintain | Own a persisted state machine |
| Langfuse | Optional inspection of latency, usage, retrieval and failures | Hosting/account and telemetry maintenance; no correctness guarantee | Redacted logs and evaluation reports |

We retain LangChain/LangGraph because you chose them and now exercise their runtime
behavior. Keep Langfuse optional until dashboard use proves it saves debugging time.
No framework choice improves accuracy by itself; frozen evaluations and deterministic
guardrails remain the evidence. Revisit these choices after evaluating real prototype
workflows rather than adding more framework features by default.
