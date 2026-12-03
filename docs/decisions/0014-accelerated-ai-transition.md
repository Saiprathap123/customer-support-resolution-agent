# ADR 0014: Finish the refund path and begin a small AI runtime

2026-12-03: user explicitly requests faster progress toward agents, harness and
observability, and chooses a free hosted model endpoint. This authorizes beginning
the Stage 2 foundation; do not silently describe the full product or all Stage 1
investigation paths as complete.

Deliver coherent batches, keep tested commits on the existing branch, and retain
financial/ownership/approval controls. Finish externally verified refund-ticket closure
and minimum trace correlation before exposing any model-assisted workflow.

- Ticket completion requires a succeeded refund, a stable server-generated update,
  and a matching provider read after update. Reads/writes occur outside DB transactions.
  Lost update responses can be recovered by lookup. Retrying ticket synchronization
  never calls the payment provider; late failures cannot undo a completed local sync.
- Workflow trace IDs are stable, tenant-scoped 32-character hex values persisted on
  runs and exposed in scoped run inspection. Metadata allowlists identifiers only.
  This is correlation foundation, not hosted span export; SDK instrumentation follows
  with the first agent. Audit records remain the business evidence.
- First harness exposes only read_order and preview_refund_eligibility. Identity is
  injected by server construction and each tool rechecks DB authorization. Arguments
  cannot include tenant/customer/auth fields; execution/approval tools are unavailable.
- Reserve worst-case token/cost envelopes before model calls, with step/call/time caps.
  Failed/unknown calls do not refund reservations. Gateway socket timeouts must bound
  network calls; budget checks alone do not cancel in-flight I/O. Provider spend limits
  remain necessary when paid accounts/models are eventually introduced.
- Use Groq's documented free plan and OpenAI-compatible endpoint for initial synthetic
  experiments. openai/gpt-oss-20b is a configurable baseline candidate, not an evaluated
  quality winner. Freeze evaluation cases before selecting the production model.
  No paid fallback, routing layer, third-party shared keys or live model calls in CI.

Next: model gateway with disabled SDK auto-retries and bounded usage, versioned policy
retrieval, scoped typed tools, one LangGraph baseline, Langfuse observations, persisted
state and a synthetic live smoke test. Specialist agents/UI/workers come later.

Sources checked 2026-12-03: [Groq free-plan limits](https://console.groq.com/docs/rate-limits),
[compatibility](https://console.groq.com/docs/openai),
[structured outputs](https://console.groq.com/docs/structured-outputs),
[Langfuse trace IDs](https://langfuse.com/docs/observability/features/trace-ids-and-distributed-tracing).
