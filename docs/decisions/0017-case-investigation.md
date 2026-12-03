# ADR 0017: Scoped investigation facts and separately observed shipping

2026-12-03: implement the first agent's investigation read path before graph integration.

- GET /tickets/{id}/investigation and the investigate_ticket harness tool accept only
  a ticket ID. Identity, tenant, order and provider configuration are server-owned.
- Read ticket/order/items/payments/return/refund operations/recorded delivery in one
  SQL statement snapshot, rechecking the current access binding within that statement.
  Exclude customer profile names, emails and addresses. Complaint text is bounded to 4000
  characters and explicitly untrusted. Money remains integer minor units.
- Return at most 100 item rows, one payment (the existing schema limit) and 20 refund
  operations. Fetch one extra row to detect excess; fail explicitly rather than silently
  omitting financial facts.
- Close the DB transaction before one mock shipping GET. No retries, provider writes,
  payment calls, audit/business writes or automatic evidence ingestion.
- Reauthorize and reload a fresh snapshot after HTTP. Suppress all results if access
  was revoked; a changed tenant/order context requires retry (409), not reuse of a
  provider observation from a different case context.
- Shipping receipt tenant/order identity must match the server-owned request. Validate
  aware delivery timestamps, delivered-status/date coherence and absence of future dates.
  Keep provider facts distinct from recorded delivery; report reference/status/time
  disagreements explicitly. Never synthesize a confirmed delivery from conflicting data.
- Provider not-found, timeout, invalid response and outage are typed observations with
  current recorded facts, not claims of successful delivery. Checked-at is retrieval
  time, not the provider event time or proof its upstream data is current.
- The service grants no financial authority. Existing deterministic eligibility,
  approval and execution services remain the sole financial decision path.
- A fresh call may observe changed data. Fixed fixtures/clocks must repeat identically;
  mutable real-time observations are not promised to be identical across calls.

Verify ownership/tenant/revocation, snapshot races, transaction-free HTTP, mismatched
provider identity, missing/failed/malformed shipment responses, conflicts, list bounds,
API/harness validation and absence of business writes. No new accounts/model calls.
