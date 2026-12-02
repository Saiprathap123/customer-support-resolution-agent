# Deterministic eligibility and assessment proposals

This commit group implements financial eligibility in ordinary typed Python. Auth0
proves identity, database bindings establish access, and deterministic services calculate
the allowed action. No model, policy-text interpreter or provider decides eligibility.

## What the backend checks

For a refund ticket, require confirmed matching delivery timestamps; a nonempty full
order whose line totals equal its paid amount; one matching captured INR payment; and
a whole-order return requested within 30 elapsed UTC days after delivery, received and
inspection passed. Exactly 30 days is included. A line's paid amount already includes
its quantity; multiplying it again would over-refund.

Earlier refunded amounts prevent a second full refund. Reservations or non-failed refund
operations block new proposals while their outcome is unresolved. Missing information
does not become proof of ineligibility. Inconsistent facts and unsupported/ambiguous
policies escalate. Damaged claims require human review; shipment-status tickets do not
become refund proposals.

Select the policy effective at delivery, with inclusive start/exclusive end timestamps.
Only registered `refund/v1` is executable in this prototype: 30 days, full-order INR and
a 1000000-paise inclusive cap. Unknown versions require reviewed rules code. Stored
policy text is not executable; a digest captures text changes for future revalidation.
There is no RAG or embedding lookup here.

Above ₹10,000, a valid case can be financially eligible but escalates without an
executable proposal. The cap is an execution restriction, not a denial of entitlement.

## Your hands-on exercise

No new keys, Auth0 settings, migrations or dependencies are needed for this slice.
Use your existing local configuration, database and API startup:

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

The provider simulator does not need to run for these DB-based assessments. Business
provider calls belong in the later execution workflow, after reservation is committed.

Sign in at `/docs`; check `/auth/access`. If it returns 403, complete the
[explicit customer binding](ownership-walkthrough.md). Select a ticket you can read
using `GET /tickets`. The `eligible_refund` sample belongs to synthetic customer 1.
`python -m scripts.seed_data --preview` lists stable sample ticket/order/customer IDs.

1. Call `GET /tickets/{ticket_id}/eligibility`. This is read-only: no run, proposal,
   approval, reservation or provider operation is created.
2. For the eligible sample, expect outcome `eligible`, reason
   `ELIGIBLE_REQUIRES_APPROVAL`, amount 249900 paise and policy version `v1`.
3. Generate a request UUID in PowerShell: `[guid]::NewGuid().ToString()`.
4. Call `POST /tickets/{ticket_id}/assessments` with only:

```json
{
  "request_id": "REPLACE_WITH_THE_GENERATED_UUID"
}
```

Replace the placeholder before sending. The response is **201** for a new assessment,
with a workflow ID, structured result, and (if eligible within the cap) a pending
proposal. Its Location points to `GET /workflow-runs/{id}`. Inspect the proposal using
`GET /proposals/{id}`; hashes identify its exact action and evidence snapshot.

Repeat the POST with the same UUID: expect **200** and the original run/proposal, without
another audit event. A UUID is scoped to tenant/ticket. A new UUID requests a new
assessment; it does not reserve money or automatically supersede older proposals.

Customers can assess their own cases; support can assess within its tenant. Reviewers
can preview/inspect but cannot create assessments. Other customers' cases and historical
records return the same 404 as missing records. Caller-supplied amounts, tenant/customer
IDs or policy versions in the POST body are rejected with 422. Invalid/disabled access is denied before
business data is exposed. No role or real account binding is created automatically.

## Reading the result

| Outcome | Meaning |
| --- | --- |
| eligible | Recorded facts support a bounded proposal; human approval is still required. |
| awaiting_information | Delivery, payment, return or inspection facts are incomplete. |
| ineligible | Recorded facts fail a specific synthetic rule, such as a late return or failed inspection. |
| escalated | Manual review is needed: cap, inconsistent data, unresolved funds, damage or policy ambiguity. |
| not_applicable | The ticket is not a refund case; no refund action is proposed. |

The reason_code identifies the exact gate. `financial_eligible=null` means no definitive
financial finding, not a denial. Above-cap cases retain `financial_eligible=true` when
other rules pass. No proposal exists for non-eligible outcomes.

Runs await approval/information, escalate, or complete the assessment without an action.
Ticket status is unchanged: a completed assessment is not a resolved support case.
No pending approval row is fabricated here. Explicit requests, reviewer decisions and
24-hour approval validation are covered by the [approval exercise](approval-walkthrough.md).
Fresh execution checks, reservations and refunds are the next commit group.

## Snapshot and retry semantics

A proposal contains a protected typed action/evidence payload and SHA-256 hashes. Read
paths validate its format, hashes, normalized amount/order/policy and original eligible
decision. Database triggers reject content changes. The public response omits the full
snapshot; names, emails, complaint text and raw policy chunks are not copied into it.
Policy chunk text is represented by a digest; payment reference is retained privately
to bind later execution to the verified payment.
Routine ticket/workflow status progression is excluded from the financial hash so normal
approval processing will not invalidate its own evidence. Order/payment/return/balance
facts and the ticket's category/ownership remain bound to the snapshot.

Replays are historical. If evidence changes after an assessment, reusing its request UUID
returns the old result. A fresh GET preview or new request UUID uses current facts.
Eligibility is not a promise of future execution: approval/execution must revalidate
authority, current evidence, policy, balance and expiry before any financial action.

Creation locks the order before the ticket and commits workflow/proposal/audit together.
Concurrent identical requests produce one run/proposal. No transaction spans a provider
call. Generic DB errors remain conservatively non-retryable for POSTs; after an uncertain
response, preserve the UUID and explicitly replay the identical request or inspect the
known run. Never generate a fresh UUID automatically as a retry.

All financial evidence comes from one PostgreSQL statement snapshot. Parent row locks
alone do not prevent concurrent changes to payment or inspection rows. The coherent
snapshot prevents an old passed inspection and a new captured payment from being
combined when no committed state was actually eligible. A real concurrent-writer test
reproduces that race and confirms no proposal is created.

## Files and verification

- `app/schemas/eligibility.py`, `app/services/eligibility.py`: immutable typed facts and pure rules.
- `app/services/refund_facts.py`: scoped fresh DB evidence and canonical hashing.
- `app/schemas/assessments.py`, `app/services/assessments.py`: versioned snapshots and atomic history.
- `app/api/assessments.py`: typed preview, assessment and historical inspection routes.
- `tests/unit/test_eligibility.py`, `tests/integration/test_assessment*.py`: exact boundaries,
  synthetic scenarios, stale-session refresh, real concurrency, audit rollback and signed-token HTTP.

The tests do not approve or execute a financial operation. No application provider
integration, worker, Langfuse export, agent or LLM work is claimed by this slice.
