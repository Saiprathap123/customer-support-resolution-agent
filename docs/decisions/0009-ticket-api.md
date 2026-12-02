# ADR 0009: Owned ticket creation and scoped inspection

Status: Stage 1 implementation contract, 2026-12-02. Builds on merged PR #6.

## Contract

- `POST /tickets` accepts only order_id, category and summary. Customer and tenant come
  from current database authority and the permitted order, never supplied identity fields.
- Customers can create tickets only for their orders. Support can create for orders in
  its tenant. Reviewers have inspection access only in this slice. No role grants occur.
- Categories are the existing order_status, refund and damaged_item enum values.
  Summary is stripped plain text, 1–4000 characters; reject extra fields and invalid IDs.
- Tickets start open, provider_sync_status pending. Opening a refund ticket is not a
  finding of eligibility, an approval, a reservation or a refund operation.
- `GET /tickets/{id}` returns the permitted ticket or the same 404 for missing/hidden
  records. Customers see only their tickets; support/reviewer see only their tenant.
- `GET /tickets` returns a bounded page (limit 1–100, default 20; offset 0–10000), with
  stable created_at-desc/id-desc ordering and has_more. Optional status/category/order
  filters narrow the authorized scope; they never expand it. No total-count query.
  Offset pagination is not a snapshot; concurrent inserts can shift later pages.
- Ticket writes and a ticket_created audit event commit atomically. Audit contains
  binding/ticket/order IDs and category, not complaint text, tokens or customer contact.
  The service owns invariants; the HTTP adapter owns commit/rollback and response status.
- Authenticate before a DB session is opened. No provider call or workflow is started.
- Successful creation returns 201 and Location. Protected responses/errors are no-store.
  Request-validation errors return a redacted typed 422 without echoing request inputs.

POST retries intentionally create separate tickets: no ticket request-idempotency
contract is claimed here. Clients must check the scoped list after an uncertain response
instead of automatically retrying. Refund idempotency will be a separate financial
guarantee. No ticket status/owner update or delete route is introduced.

## Build and verification

1. Extract the existing auth/session dependency construction for reuse by route modules;
   preserve existing verified-identity and order behavior with regression tests.
2. Write schema and real-PostgreSQL service tests first, then implement scoped reads,
   creation and audit evidence. Prove foreign owner/tenant and reviewer write denial.
3. Add thin typed HTTP routes; test with real RSA-signed tokens and PostgreSQL, including
   invalid inputs, spoofed identity fields, pagination/filters, rollback and DB errors.
4. Document the manual Swagger exercise, run full checks, review and submit a PR.

No migration, dependency, frontend, LLM, provider adapter or financial execution is
required. The next feature introduces configurable provider mocks and deterministic
eligibility/proposals; all approval and financial enforcement remains server-owned.
