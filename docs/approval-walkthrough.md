# Human approval without moving money

An assessment says whether recorded facts support a bounded refund proposal. An approval
records an independent reviewer's decision about that exact proposal. The execution
service checks current authorization and evidence before reserving money.

## Prepare locally

Use the existing feature branch, database and Auth0 custom API configuration. No new
provider keys or Auth0 API permissions are needed. Apply the new workflow-state migration:

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

Keep your existing customer binding. In a separate browser profile or private window,
sign in at `/docs` with a **different Auth0 account**, then call `/auth/me`. Copy only
its subject. The subject must differ from the proposal creator and approval requester.
This enforces separate identities; it cannot establish whether two accounts represent
different physical people. Operational reviewer assignment remains a trusted admin task.

Use the synthetic tenant UUID from the [ownership exercise](ownership-walkthrough.md).
Preview the reviewer grant, inspect it, then apply it yourself:

```powershell
uv run --locked python -m app.auth.manage_access --subject "REVIEWER_SUBJECT" --tenant-id TENANT_UUID --role reviewer
uv run --locked python -m app.auth.manage_access --subject "REVIEWER_SUBJECT" --tenant-id TENANT_UUID --role reviewer --apply
```

The CLI will refuse an identity that already has a different binding. Do not promote
your customer account for this exercise. No reviewer grants are created by seeding.
Call `/auth/access` from each browser to confirm customer versus reviewer access.

## Request, review and inspect

1. As the customer, follow the [eligibility exercise](eligibility-walkthrough.md) to
   assess the `eligible_refund` ticket. Keep the proposal ID and `payload_hash` from
   the response. Reuse the assessment's request UUID only for replay; a new assessment
   requires a new UUID. A reviewer can inspect but cannot create proposals.
2. Call `POST /proposals/{proposal_id}/approval-requests` as customer (or tenant support):

   ```json
   {"expected_payload_hash": "COPY_THE_PROPOSAL_PAYLOAD_HASH"}
   ```

   Expect 201 with the approval ID, `pending` state, request time and expiry. Repeat
   the same request: expect 200 with the same ID/deadline. This explicit step starts
   the 24-hour clock. It does not begin at assessment or at the reviewer's decision.
3. As the reviewer, call `GET /approvals`. It defaults to pending, unexpired requests
   within that reviewer's tenant. Pagination uses `limit` (1–100) and `offset` (0–10000).
   To inspect recorded approvals, use `decision=approved&active_only=false`; rejected
   history uses `decision=rejected&active_only=false`.
4. Review the ticket, order and proposal with their existing GET endpoints. Then call
   `POST /approvals/{approval_id}/decision`:

   ```json
   {"expected_payload_hash": "COPY_THE_PROPOSAL_PAYLOAD_HASH", "decision": "approved"}
   ```

   Expect 200, an `approved` proposal/workflow, and the server-established reviewer
   binding ID. Identical decision/hash replay by that reviewer produces no duplicate
   audit event. A conflicting decision or a different reviewer cannot replace it.
   Use `rejected` on a separate new proposal to exercise rejection.
5. Call `GET /approvals/{id}` and `/validation`. An unchanged, unexpired approval with
   a currently enabled reviewer returns `APPROVAL_VALID`. At exact expiry it is invalid.
   Approval after 20 hours leaves 4 hours, not another 24. These endpoints never reserve
   or refund funds, contact a provider, or close the ticket.

## Refusal and recovery

- Customer/support cannot decide; reviewer cannot request review. Missing or disabled
  bindings return 403. Foreign/missing approval IDs return the same 404. A role change
  cannot allow the proposal initiator or approval requester to approve their own work.
- Wrong hashes return 409. Caller-supplied amount, identity, expiry or extra fields
  return 422. Financial values come from the protected proposal and server logic.
- Changed financial evidence invalidates a proposal (`PROPOSAL_STALE`) and escalates
  its workflow. Expiry returns `APPROVAL_EXPIRED`. Command refusal records those state
  changes and audit events atomically before returning 409. Read-only validation
  reports unusability without changing records. A fresh assessment/proposal/request
  is required; there is no renewal or decision-overwrite endpoint.
- A recorded decision remains historical after expiry, invalidation or reviewer
  disablement. Its `decision` can remain `approved` while `state` is `expired` or
  `invalidated`. Recorded `approved` state alone does not prove current usability;
  `/validation` also checks authority and financial evidence.
- A backward server-clock correction cannot make a future-dated decision usable;
  validation fails closed until the decision timestamp is reached.
- For a disposable reviewer identity, repeat its exact grant arguments with
  `--disable --apply`. Validation then reports `REVIEWER_AUTHORITY_REVOKED`; the old
  decision remains unchanged. The CLI cannot re-enable a disabled binding.

GET validation briefly locks the order/proposal/approval and authority rows to refresh
state consistently. It writes no business state or audit event and releases locks when
the request ends. Its result is advisory: future execution must repeat the checks in
its own reservation transaction. There is no background expiry sweep in this slice;
deadlines are enforced whenever commands or validation inspect them.

Automated PostgreSQL tests cover exact expiry, waiting past expiry, conflicting concurrent
reviewers, concurrent invalidation, access boundaries, hash mismatch, replay, revocation,
stale evidence and audit rollback. Continue with the [refund execution exercise](refund-execution-walkthrough.md)
for reservation, stable-key execution and reconciliation without a transaction over HTTP.
