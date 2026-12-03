# Execute an approved synthetic refund and recover safely

The database tracks our financial commitment; the independent mock provider records
whether it accepted the refund. A timeout cannot establish that no money moved, so
uncertain operations keep reserved funds until provider evidence resolves them.

## Start locally

No new accounts or keys are needed. Keep existing Auth0 settings. Apply the dispatch
history/in-flight state migration and seed both independent stores:

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
uv run --locked python -m mock_services.seed_data --apply
```

Start the simulator in one terminal, from the repository root:

```powershell
uv run --locked uvicorn mock_services.main:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
```

Start/restart the main API in another:

```powershell
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

`MOCK_PROVIDER_BASE_URL` defaults to `http://127.0.0.1:8010` and only accepts loopback
HTTP origins. `MOCK_PROVIDER_TIMEOUT_SECONDS` defaults to 1. Simulator fault settings
are separate; restart its process after changing them. Its SQLite state survives restarts.

## Execute and inspect

1. Complete the [approval exercise](approval-walkthrough.md) on an eligible, previously
   unrefunded order. Keep the proposal ID and displayed `payload_hash`.
2. As its customer or tenant support, call `POST /proposals/{id}/refund-operations`:

   ```json
   {"expected_payload_hash": "COPY_THE_APPROVED_PROPOSAL_HASH"}
   ```

3. Normal success returns 201 with `status=succeeded`, operation ID, stable key, amount
   in paise, dispatch count and provider reference. GET the response's Location to
   inspect it. Repeating execution returns the same operation with 200 and no new write.
4. Inspect `/orders/{id}`: reservation returns to zero and refunded amount increases
   once. The proposal becomes `executed`. Ticket/workflow remain `processing`, with
   provider synchronization pending. POST `/refund-operations/{id}/sync-ticket` to
   independently update and verify the external ticket, then complete the case. Retry
   this endpoint after 202/unconfirmed sync; it never sends another payment write.

Reviewers can inspect operations but cannot execute/reconcile/retry. Current bindings,
ownership and tenant scope are enforced. Foreign/missing IDs return the same 404.
Caller-supplied money, keys, reviewer identities or extra fields return 422. Expired,
revoked or stale approval cannot authorize a new dispatch.

## Recover an uncertain result

Use a fresh approved proposal before its order has been refunded. Seeding preserves
existing refunds and deliberately does not reset financial history.

Stop the simulator and restart with a terminal-specific fault override:

```powershell
$env:MOCK_PAYMENTS_MODE = "uncertain_refund"
uv run --locked uvicorn mock_services.main:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
```

Execute the proposal: expect 202/`pending_reconciliation`. The simulator stored success
but returned uncertainty. The application retains the reservation and does not retry.

POST `/refund-operations/{id}/reconcile` with no body. Lookup of the original key records
the existing successful receipt, returning 200/succeeded. The provider has one refund,
and local accounting applies once. Recovery can record prior success after approval
expiry or reviewer disablement: it authorizes no new payment. Caller access is still required.

## Missing lookup and explicit retry

Simulator mode `timeout` stops before recording a refund. Even an explicit missing
lookup cannot prove that an earlier request will never arrive. Reconciliation returns
202, retains funds and records `PROVIDER_REFUND_NOT_FOUND`.

Restore simulator mode `success`, then POST `/refund-operations/{id}/retry` with the
same expected proposal hash. Retry first looks up the original key. Only a confirmed
missing lookup permits redispatch, after checking current caller/reviewer authority,
the original approval deadline and unchanged financial evidence. It discounts only
this operation's own reservation/evidence, then commits another attempt before HTTP.
The request and idempotency key remain exactly the same.

There are at most three dispatches including the first. Failed/uncertain lookup never
triggers a payment write. Expired authorization or changed evidence returns 409, keeps
funds reserved and does not pay again. A definite rejection releases funds only for the
sole initial dispatch. After multiple dispatches, one negative result cannot establish
that all earlier calls failed. Key conflicts also retain the reservation.

An older operation with no recorded dispatch count can be inspected/reconciled, but
cannot be redispatched (`REFUND_HISTORY_UNSUPPORTED`). Unknown history is never treated
as proof that an operation has had only one attempt.

Remove a terminal override after stopping the simulator:

```powershell
Remove-Item Env:MOCK_PAYMENTS_MODE
```

Restart it; a mode explicitly configured in `.env` still applies.

## Guarantees and limits

Reservation, operation/proposal state and audit commit together. No transaction spans
HTTP. A crash before dispatch leaves a durable submitted operation; a crash after
provider success leaves the same key for recovery. Concurrent receipts cannot account
twice, and terminal results cannot be overwritten.

This slice has no periodic worker, automatic retry, force-release endpoint, in-flight
approval renewal or live integration. Expired unresolved
operations stay reserved for reconciliation/operator escalation. The application does
not invent proof that a late request cannot succeed. Only synthetic funds/data are used.
