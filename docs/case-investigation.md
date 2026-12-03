# Case investigation tool

The first agent needs evidence before selecting policies or proposing a resolution.
`GET /tickets/{id}/investigation` and the harness's `investigate_ticket` tool now share
one read-only service for that work. This step makes no model calls and needs no new
accounts or keys. LangGraph routing and generated proposals follow separately.

## Evidence returned

- Recorded ticket category/status and complaint, order, line items, payment, return,
  refund operations and recorded shipment, from one PostgreSQL statement snapshot.
- A separate mock shipping-provider observation from exactly one GET. Its outcome is
  `observed`, `not_found`, `unavailable`, `invalid_response` or `conflict`.
- Explicit source labels, database read time, provider fetch time and conflict codes.
  `financial_authority` is always false.

`observed` means a validated provider response matched the requested tenant/order and
agreed with recorded shipment fields; it does **not** mean the shipment was delivered.
Always inspect `shipping.data.status`. `checked_at` is our fetch time, not the provider's
event/update time or a guarantee of freshness. A timeout never becomes a delivery claim.
Matching identity alone does not establish agreement: tracking reference, shipment
status and delivery time are compared, including the order's recorded delivery time.
Missing, naive, future or status-inconsistent provider delivery dates are rejected.

Database and provider facts cannot be an atomic cross-system snapshot. The service
reauthorizes and reloads the recorded facts after HTTP; the returned database snapshot
can therefore be newer than the provider observation. Conflicts remain visible. Nothing
is written back automatically, and deterministic eligibility still uses its own protected
database facts. Payments/returns/refund statuses here are recorded facts, not live payment
provider confirmations. Use the existing refund reconciliation API for uncertain refunds.

## Access and limits

Only a ticket ID is accepted. Current database membership determines tenant and customer
scope; support/reviewer roles can read within their tenant. Access is checked before
the provider call and again afterward. Revocation suppresses the result; a changed
tenant/order context returns `CASE_CHANGED_RETRY` (409). Missing/foreign tickets both
return 404. Malformed/oversized recorded evidence returns `CASE_DATA_INVALID` (409).

The service closes each database transaction before external HTTP. It never calls
payment execution, writes business/audit rows, retries HTTP or follows provider-selected
URLs. Provider configuration is server-owned. Harness calls consume a step/time budget
and no model-call budget. The default loopback client has a one-second socket timeout;
server-injected clients can use existing settings. A socket timeout is not a hard whole-
request deadline; the harness checks its run deadline again before returning evidence.

Return limits are 100 item rows, one payment (existing schema constraint), 20 refund
operations and 4000 complaint characters. Excess fails explicitly; financial records
are not silently truncated. Customer profile names/emails/addresses and payment-provider
references are excluded. Complaint text is explicitly `untrusted_customer_text` and can
still contain personal information or hostile instructions. It is not redacted here;
future model/trace export must omit or redact it and preserve the untrusted-data boundary.

## Try it

Use the existing setup to migrate and seed the application and mock provider. Start
the local provider and API in separate terminals:

```powershell
uv run --locked python -m mock_services.seed_data --apply
uv run --locked uvicorn mock_services.main:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
```

```powershell
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

Authorize in `http://127.0.0.1:8000/docs`, list accessible tickets and call
`GET /tickets/{ticket_id}/investigation`. Compare `facts.recorded_shipment` with
`shipping.data`. If the mock provider is stopped, recorded facts remain available with
an explicit unavailable observation. All responses use `Cache-Control: no-store`.

For the order-in-transit case, a matching seeded provider returns `observed` with status
`in_transit`, not a delivered result. For the refund case, inspect the recorded payment,
received return and inspection before using the separate eligibility endpoint. No
financial action occurs from either investigation or eligibility preview.

Tests cover owned/foreign/missing access, revocation during HTTP, context changes, fresh
post-response facts, concurrent child edits, fixed-input repeatability, provider failures,
date validation, bounded evidence, no business writes and typed API/harness arguments.
See [ADR 0017](decisions/0017-case-investigation.md) for the design contract.
