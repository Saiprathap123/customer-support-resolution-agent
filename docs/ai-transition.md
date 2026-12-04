# First AI milestone and your account setup

The first AI path will investigate a synthetic support case, retrieve effective policy
passages, and produce a typed proposal with citations. Financial decisions remain in
the existing services. A model cannot authenticate, approve or execute a refund.

## Implemented now

- [First LangChain + LangGraph analysis path](first-agent.md): bounded evidence-selection
  agent, shared gateway/harness budget, opt-in API and final snapshot/citation validation.
  The advisory API stays read-only; the explicit [proposal handoff](agent-proposal-handoff.md)
  creates a deterministic pending proposal with sealed source evidence and successful-request
  replay. [Durable runs and optional tracing](durable-agent-and-tracing.md) add scoped
  PostgreSQL checkpoints, explicit resume and bounded redacted Langfuse export.

- POST `/refund-operations/{id}/sync-ticket` after provider-confirmed refund success.
  It verifies the external ticket before completing the workflow. A timeout or mismatched
  provider state returns 202 with failed sync; repeat the same endpoint to recover.
  Customer/support write access is required; the payment is never repeated.
- Stable `langfuse_trace_id` on newly assessed runs, exposed by workflow inspection.
  `app/observability/context.py` supplies an allowlisted context and run/session IDs.
  These IDs do not yet create hosted Langfuse traces. Existing runs are not backfilled.
- `app/harness/runtime.py`: read-only typed tool dispatch with server-injected identity,
  fresh authorization, allowlists and step/time/call/token/cost reservations.
  Financial execution tools remain excluded. The [model gateway](model-gateway.md)
  supports bounded hosted generation and a separately invoked synthetic smoke test.
- [Policy retrieval](policy-retrieval.md): ticket-scoped English full-text search,
  effective-date selection, whole passages and content-bound citations; exposed through
  FastAPI and the read-only harness. This makes no hosted calls. Operator ingestion and
  generated answers are still pending.
- [Case investigation](case-investigation.md): scoped recorded facts plus a separate
  mock shipping observation, transaction-free HTTP and authorization after the response.
  Available through FastAPI and the typed harness; no financial action or model call.

## Your hands-on task

1. Create a [Groq account and API key](https://console.groq.com/keys). Use the free plan.
   Its current [limits](https://console.groq.com/docs/rate-limits) are per organization
   and model; availability is not an unlimited inference allowance.
2. Put the key in ignored `.env` as `GROQ_API_KEY=your_key`. Never put a real key in the
   tracked `.env.example`, documentation, source code or chat. The gateway reads this
   setting only when invoked; adding the key or starting the API makes no model calls.
3. Create your own [Langfuse project](https://cloud.langfuse.com), then put its public
   and secret keys into the existing `.env` entries. Keep `LANGFUSE_ENABLED=false`
   until you are ready to enable export and run the synthetic trace check. Export is now
   implemented; no SDK or global instrumentation is needed. Do not share the secret key.

No paid fallback will be enabled. Groq supports an [OpenAI-compatible endpoint](https://console.groq.com/docs/openai).
The initial configurable model candidate, `openai/gpt-oss-20b`, supports [strict structured outputs](https://console.groq.com/docs/structured-outputs).
It still needs our held-out evaluation; schema compliance does not prove business correctness.

## Next build batch

Next add operator policy ingestion and evaluate the first LangChain/LangGraph path.
Durable checkpoints and optional Langfuse export are implemented. Category-specific keyword hints
cover the frozen evidence labels, but raw-question retrieval remains 2/8; held-out live
agent evaluation and complaint classification are still required. The seeded policy
experiment does not complete ingestion or production deployment readiness.
Tests use fake/recorded model responses; a separately invoked synthetic smoke test will
verify the hosted endpoint once your local key is ready. Shipping/order investigation
read paths will feed that same agent; no specialist-agent framework or UI polish first.

Backend completion exercise: after a succeeded refund, call its `/sync-ticket` endpoint,
inspect `/tickets/{id}` for resolved/succeeded and `/workflow-runs/{id}` for completed
plus its stable trace ID. Ticket updates remain separate from financial accounting.
