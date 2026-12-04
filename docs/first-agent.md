# First LangChain + LangGraph analysis path

LangChain 1.5.2 provides the bounded model/tool loop inside a LangGraph 1.2.25 workflow.
Versions are locked in uv.lock. The workflow reuses the existing gateway, harness and
business services. There is one budget ledger, one permitted model-facing read tool
and no automatic model/provider retries or fallback.

```mermaid
flowchart LR
    A[Investigate authorized ticket] --> B[Deterministic eligibility]
    A -->|Provider evidence unavailable| F[Escalate]
    B --> C[LangChain evidence-selection agent]
    C -->|Validated search decision| D[Scoped policy search]
    D --> C
    C -->|Typed final decision| E[Revalidate facts and citations]
    E --> G[Advisory recommendation]
    E -->|Invalid or changed evidence| F
```

## What the model does

The model selects short policy searches and citation IDs, then returns one typed
recommendation. Our adapter turns validated JSON decisions into LangChain tool calls;
the provider's native function-call transport is not used. LangChain create_agent
executes the loop; LangGraph coordinates the surrounding phases.

The server injects identity and ticket ID. The model-facing search tool accepts only
`query`, with one passage per search and at most three searches. It cannot choose tenant,
order, URLs, result counts, budgets or execution tools. The same server-owned budget
covers model calls, tools, pre-call authorization and final validation: at most four
model calls, 24 steps, 60000 conservatively reserved tokens, 20000 estimated micro-USD
and a 60-second run budget. Socket/query operations retain their existing timeout limits;
the run deadline is checked around operations and is not a hard cancellation of sync SQL.
Estimated cost uses configured paid tariffs even on a free account, not an invoice.

The model receives category/eligibility enum signals, keyword hints and approved
synthetic policy passages. Raw complaint, customer profile, order/payment identifiers
and monetary amounts are excluded. Edited/unknown policy text fails export validation.
This seed-text allowlist is deliberate for the synthetic prototype; operator ingestion
and an explicit model-export approval policy remain future work.

The ticket category is currently recorded by the caller when creating the ticket;
this agent does not classify raw customer complaints. Model-generated prose is not
returned: customer-facing messages use server templates. This baseline tests bounded
evidence selection, rather than unrestricted customer conversation.

## Controls around the agent

- Ownership is checked before investigation, before each model call and before response.
- DB transactions close before model/provider HTTP. Final validation uses a short,
  read-only REPEATABLE READ snapshot to compare case facts, eligibility and citations.
- Selected citations must have actually been returned in this run. Missing required
  sections, forged/duplicate citations, changed evidence or a recommendation contradicting
  deterministic checks cause escalation. The model may conservatively escalate.
- Failure responses omit stale case evidence. Access denial remains a redacted 403/404.
- Framework tracing is explicitly disabled, including when ambient LangSmith tracing
  variables are set. Optional [redacted Langfuse export](durable-agent-and-tracing.md) is
  available separately; generation usage, prompt hashes,
  model/version and conservative budget reservations are returned as typed metadata.
- `financial_authority` is false. Analysis creates no proposal, approval, refund,
  workflow or audit row. Existing deterministic assessment/approval APIs remain the
  path to a financial action and revalidate their own facts independently.

## Try the API

Follow the investigation walkthrough to seed/start PostgreSQL, the provider and API.
Put the existing Groq key in ignored `.env` and explicitly set:

```dotenv
AGENT_ENABLED=true
```

Restart the API, authorize in `/docs`, and POST to
`/tickets/{ticket_id}/agent-analysis` with no body or `{}`. The disabled default returns
503 `AGENT_DISABLED` and makes no model calls. Invalid authentication is rejected first.
Caller-supplied model, tenant and budget fields are rejected. All responses use no-store.

A successful eligible-refund analysis recommends `request_approval` with policy citations
and the server's eligibility result. It does not create an ActionProposal. The separate
[proposal handoff command](agent-proposal-handoff.md) runs server-owned analysis, creates a
deterministically checked proposal and preserves sealed evidence for independent review.
Shipping analysis reports
the provider status; damaged-item analysis requests information/human review.

Repeating this advisory POST starts a new analysis/model budget. Use the separate
[durable run API](durable-agent-and-tracing.md) for checkpoint/resume and stable request replay.
Configuration/model failures and exhausted budgets return HTTP 200 typed escalations.
No aggregate per-tenant rate/spend limiter is implemented yet; leave this experimental
endpoint disabled outside controlled prototype testing.

## Measured evidence and limits

The [original retrieval baseline](retrieval-evaluation.md) remains unchanged: only 2/8
natural questions found required evidence directly. Category-specific keyword hints now
retrieve every required section across the 20 relevance cases, with macro recall 1.0
and precision 0.667. The broader context includes extra sections. This measures the hints,
not a live model's ability to choose them or answer unseen complaints.

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://support:support-local-only@127.0.0.1:55432/support_test'
uv run --locked pytest tests/integration/test_query_hint_coverage.py -qs
uv run --locked pytest tests/integration/test_agent_analysis.py tests/integration/test_agent_api.py -q
```

Automated graph tests use real frameworks, isolated migrated PostgreSQL and fake HTTP
model/provider responses. They cover all three categories, invalid citations, changed
facts/policies, revocation, financial recommendation mismatch, model timeout, call budget,
privacy, tracing suppression and zero business writes. They do not establish live-model
accuracy. Stage 2 still needs held-out agent evaluation, complaint classification
and operator policy ingestion. Durable phase recovery and optional tracing are implemented.

Sources and design decisions: [ADR 0018](decisions/0018-langchain-langgraph-baseline.md).

## Hosted connectivity verification

Verified 2026-12-03 with `support-evidence-agent-v2`: one synthetic shipping analysis
returned `report_shipment`, `SHIPMENT_PROVIDER_OBSERVED` and one validated citation,
using two model calls and 1161 reported tokens. Estimated cost metadata was 223 micro-USD,
not an invoice. This used an isolated test schema, a fake shipping response and the real
Groq endpoint; the schema was removed afterward. No payment operation was performed.
This is a connectivity/protocol smoke, not held-out accuracy evaluation.

Prompt v2 explicitly requests JSON decision records, leaving tool execution to LangChain.
Groq rejected the earlier prompt after the model attempted native tool use. The schema
and local safety checks remain unchanged; [Groq documents](https://console.groq.com/docs/structured-outputs)
that structured outputs and native tool use are not supported together.
