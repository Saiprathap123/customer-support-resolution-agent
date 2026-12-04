# ADR 0020: Durable analysis and optional redacted tracing

2026-12-04: complete checkpoint/resume and Langfuse export together, without granting
the model financial authority. Keep LangChain/LangGraph as already selected by the user.

- Add tenant-scoped agent runs, native LangGraph checkpoints and pending writes in
  PostgreSQL, managed by Alembic. Use a small SQLAlchemy checkpoint adapter to reuse the
  existing engine, short transactions and tenant constraints. Serialize plain JSON and
  explicitly validate known DTOs; never deserialize arbitrary Python constructors.
- Run IDs derive from tenant, initiating binding, ticket and request UUID. APIs expose
  scoped inspection and explicit resume, not arbitrary thread IDs/checkpoint editing.
  A bounded lease/fencing token excludes concurrent workers; no DB lock spans HTTP.
- Persist budgets and elapsed active time. Downtime is excluded, but runs expire after
  24 hours. A model-phase marker is committed before model work. Clear it only when
  native pending writes contain the complete phase output. Interrupted uncertain model
  phases fail closed; do not replay unknown external calls or reset budgets.
- Persist evidence ledger and generation metadata as graph state, not only instance
  attributes. A new process restores state, reauthorizes and revalidates case/policy
  evidence. Completed run inspection is historical; proposal creation still performs
  the final deterministic transaction and independent human approval remains required.
- Export complete, bounded observations via Langfuse's supported OTLP/HTTP JSON endpoint
  with Basic Auth and ingestion-version 4. No SDK/global auto-instrumentation or collector.
  Tracing is optional, off by default, best effort, short-timeout and failure-isolated.
  Export only identifiers, timings, codes, hashes, counts and model usage/cost estimates;
  never prompts, complaint text, policy content, tokens or financial/account details.
- LangChain saves us maintaining a model/tool loop; LangGraph provides checkpoint and
  scheduling semantics. Both can be replaced at their bounded interfaces. Langfuse is
  diagnostic tooling, not a correctness or audit dependency. No measured accuracy or
  maintenance benefit is claimed merely from adding a framework.

Sources: https://reference.langchain.com/python/langgraph/checkpoints and
https://langfuse.com/integrations/native/opentelemetry (HTTP/JSON, endpoint and mappings).
