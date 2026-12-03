# ADR 0016: Scoped, date-bound lexical policy retrieval

2026-12-03: user authorized the next step after the RAG what/why/how briefing.
Implement the retrieval component only: no embedding service, model call, LangGraph
workflow, financial action or new account is required.

- Start with PostgreSQL 17 English full-text search over existing policy chunks.
  plainto_tsquery treats the bounded query as plain text and requires its surviving
  terms; lexical ranking is not eligibility, confidence or semantic understanding.
- Derive tenant, customer scope and policy family from authenticated DB membership
  and the ticket. Caller/model cannot choose dates, tenants, document IDs or versions.
  Refund/damage policy anchor is confirmed delivery (matching order/delivery dates);
  shipping communication policy anchor is server request time, including undelivered orders.
- Select effective_from <= anchor < effective_to, with null upper bound unbounded.
  Missing/ambiguous versions or unconfirmed dates return explicit no-evidence outcomes.
  Missing and inaccessible tickets remain indistinguishable.
- Scope, applicable documents and ranked chunks come from one SQL statement snapshot.
  Current binding is checked again within that snapshot. Do not combine policy selection
  from one committed state with passages from another.
- Add an English to_tsvector GIN expression index through Alembic. No stored embeddings
  or separate vector database. Index maintenance follows content updates automatically.
- Return at most five whole passages, each at most 4000 characters and at most 6000
  content characters total. Do not silently cut conditions from a passage. Oversized
  hits are omitted with explicit context-limited/more-matches metadata. Operators must
  provide sensibly chunked policies; ingestion/chunk authoring tooling follows separately.
- Citations bind tenant/document/chunk/version/section/effective bounds/source/content
  hash. Ranking/query changes do not alter a citation; changed evidence does. Generated
  citation selections must belong to the exact returned result and cannot be duplicated.
- Policy content is untrusted data. Retrieval never follows its instructions or source
  URI. Agent prompt construction must preserve this boundary. Financial services and
  their protected snapshots continue to decide all eligibility/approval/execution.
- Expose a read-only POST /tickets/{id}/policy-search and a search_policy harness tool.
  Query bodies/contents are not logged; no business/audit rows are written by retrieval.

Verify lexical regressions, access/tenant boundaries, date edges, missing/overlapping
policies, changed citations, prompt-injection text, deterministic ties, context limits,
same-snapshot races, migration drift and API/harness validation. No hosted model tests.

Sources: [PostgreSQL 17 query parsing and ranking](https://www.postgresql.org/docs/17/textsearch-controls.html),
[GIN search indexes](https://www.postgresql.org/docs/17/textsearch-indexes.html).
