# Policy evidence retrieval

The retrieval step finds applicable policy passages for an authenticated ticket.
It is the retrieval part of RAG: generation is not connected yet. No model call,
embedding API, additional dependency or new account is needed for this step.

## What, why and how

PostgreSQL searches the existing synthetic policy chunks using English full-text
search. It matches surviving query terms (including stemming) and ranks the matching
passages. This provides a cheap, inspectable baseline before measuring whether semantic
retrieval is needed. Use short keywords such as `refund approval`, `return inspection`
or `captured payment`. A long complaint is not necessarily a good lexical query.
Ranking scores are search ordering, not confidence or financial eligibility.

The server derives the tenant and customer scope from the current access binding,
then derives the policy family from the ticket category. Refund/damage policy uses
confirmed delivery time; shipping communication policy uses server request time so
undelivered orders can still be investigated. Dates use inclusive start/exclusive end.
Missing, overlapping or undated evidence is reported explicitly; no arbitrary version
is chosen. Authorization, version selection and passage reads share one SQL snapshot.

Each citation binds the document, chunk, version, section, source, effective bounds,
tenant and SHA-256 content hash. Dates are normalized to UTC before hashing. A different
query does not change an unchanged citation. Changed content or metadata does. The
`resolve_citations` helper rejects IDs outside the exact search result and duplicates;
later generation must use that helper and cannot invent citations.

Policy prose is marked `untrusted_policy_text`. Embedded instructions grant no tool
permissions; source URIs are references and are never fetched. A citation identifies
retrieved evidence; it does not prove that a generated claim follows from that evidence.
Financial eligibility, amount calculation, approval and execution still use deterministic
services and their protected snapshots.

## Try it locally

Apply the search-index migration and seed synthetic data using the existing commands:

```powershell
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

Authorize at `http://127.0.0.1:8000/docs` with your existing Auth0 login and access
binding. List your accessible tickets, choose a refund ticket and execute
`POST /tickets/{ticket_id}/policy-search` with:

```json
{"query": "refund approval", "limit": 3}
```

Inspect `reason_code`, `effective_at`, `date_basis` and `passages`. Each passage includes
its citation ID, full content, policy version, section and content hash. Domain outcomes
use HTTP 200; invalid input is 422, missing/inaccessible tickets 404, unavailable access
403, and invalid stored metadata 409. All responses use `Cache-Control: no-store`.
Queries and passage contents are excluded from application request logs. Search writes
no workflow, proposal, approval, financial or audit rows.

The harness exposes the same service through `search_policy`, with only `ticket_id`,
`query` and optional `limit` arguments. Identity is injected by the server and checked
again on every tool call. Calls consume a step/time budget and no model-call budget.

## Limits and verification

Query length is 1–300 characters, results 1–5 whole passages, each at most 4000 characters
and all passage content at most 6000 characters. Oversized/non-fitting passages are
omitted, with `context_limited` and `has_more`; conditions are never silently truncated.
Only the highest-ranked `limit + 1` candidates are considered, so omission can leave
fewer results even if lower-ranked candidates exist. Policy authors need sensible chunks.

The [retrieval evaluation](retrieval-evaluation.md) now measures keyword and natural-question
quality separately and repeats each case with frozen inputs. It records misses explicitly.

This baseline uses the seeded policies. There is no operator ingestion/upload workflow,
embedding search, agent prompt construction or Langfuse span export yet. The four golden
refund queries are regression checks, not held-out model or retrieval-quality benchmarks.

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://support:support-local-only@127.0.0.1:55432/support_test'
uv run --locked pytest tests/unit/test_policy_schemas.py tests/integration/test_policy_retrieval.py tests/integration/test_policy_snapshot.py tests/integration/test_policy_api.py tests/integration/test_agent_tools.py -q
```

Tests cover ownership, cross-tenant isolation, invalid auth, date boundaries, version
ambiguity, bounded context, untrusted text, changed citations, timezone stability and
concurrent edits/revocation. Migration tests verify round-trip and metadata drift.
See [ADR 0016](decisions/0016-policy-retrieval.md) for the contract and primary sources.
