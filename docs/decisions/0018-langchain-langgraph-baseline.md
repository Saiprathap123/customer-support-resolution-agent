# ADR 0018: LangChain agent inside a bounded LangGraph analysis workflow

2026-12-03: user explicitly selects both frameworks and requests faster implementation.

- LangGraph coordinates investigation, deterministic eligibility, LangChain evidence
  selection and final validation. LangChain create_agent owns the model/tool loop.
  No second custom agent loop, automatic retry, specialist team or framework gateway.
- A BaseChatModel adapter calls our existing strict JSON Groq gateway. A validated
  decision becomes one search_policy tool call or a typed final recommendation.
  This is schema-based tool selection, not native provider tool-call transport.
- One server-owned harness/budget is shared by all model/tool calls and validation.
  Tools accept only a query; identity and ticket ID are injected. No execution tools.
- Model input contains enum signals and allowlisted synthetic policy text only. Exclude
  raw complaint, customer profile, order/payment identifiers and monetary amounts.
  Unknown/edited policy text cannot be exported until a future operator approval path.
- Supply category-specific keyword hints and measure their evidence coverage against
  the frozen retrieval cases. This is not a held-out agent accuracy measurement.
- Final citations must belong to results actually returned to this run, include the
  relevant v1 sections, and remain current. Recommendation must match deterministic
  rules or conservatively escalate. User-facing messages are server templates.
- Reauthorize before each model call and before returning. Reject changed case facts,
  changed policy citations or changed eligibility. Never hold a DB transaction during
  model/provider HTTP. On failure return a typed escalation without stale evidence;
  denied access remains 403/404 rather than exposing prior state.
- POST /tickets/{id}/agent-analysis is disabled by default (AGENT_ENABLED=false).
  Enabling it permits explicitly requested hosted calls; API startup makes none.
- This slice is advisory and request-scoped. It creates no financial proposal, audit
  row or business workflow and does not claim durable graph pause/resume. Persistent
  checkpoints, approval integration, operator policy ingestion, complaint classification
  and Langfuse span export remain subsequent Stage 2 work.
- Suppress framework-hosted tracing explicitly; retain our Langfuse direction. Do not
  export graph state to LangSmith because an ambient tracing environment variable exists.

Sources: [create_agent](https://reference.langchain.com/python/langchain/agents/factory/create_agent),
[Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api),
[tools](https://docs.langchain.com/oss/python/langchain/tools),
[tracing context](https://docs.langchain.com/langsmith/trace-without-env-vars).
