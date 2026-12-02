# ADR 0013: Reserved refunds and explicit provider recovery

Status: implement the next Stage 1 slice, using the agreed synthetic policy and mocks.
No agent, worker, live provider or automatic financial retry is introduced.

- Customer on own case or tenant support can execute an exact approved proposal.
  Reviewers inspect operations but cannot execute/retry/reconcile. All commands resolve
  current database membership; amounts, payment reference and keys are server-derived.
- In an order-first transaction, lock current authority/evidence, validate the fixed
  approval deadline and hash, reserve the amount and create one operation per proposal.
  The stable key is derived from tenant/proposal IDs. Mark the proposal processing so
  approval replay cannot invalidate a reservation created by that same operation.
- Commit before HTTP. Persist success/failure in another short transaction, even if
  authority changed during HTTP: revocation cannot erase an already issued side effect.
  A success consumes the reservation once. Only an explicit definite rejection of the
  sole initial dispatch releases it. Key conflicts and ambiguous errors retain funds.
- Execution replay returns the existing operation without another payment write.
  Reconciliation only looks up the original key; not found is not proof of no late write.
  Existing external success may be recorded after expiry, revocation or evidence change.
- Explicit retry first looks up the original key. Only a confirmed missing lookup can
  proceed to a new dispatch, after fresh approval/authority/evidence checks and using
  the exact original request/key. Remove only this operation/reservation when comparing
  current facts against the original financial evidence. Other changes block retry.
- Persist a bounded dispatch count (maximum three). Concurrent/late responses serialize
  under the order lock. After multiple dispatches, a negative response cannot prove
  that all earlier requests failed: keep the reservation pending reconciliation.
- Refund request fields and terminal outcomes remain immutable. Dispatch count may
  only increment by one, in nonterminal state. Audit each reservation, dispatch and
  outcome atomically with accounting. Downgrade must refuse to discard execution history.
- Provider-confirmed refund success does not resolve the support ticket. Ticket sync
  stays pending; a later separate command will update/verify the ticket without paying
  again. No claim that a payment was settled beyond the synthetic provider's receipt.

Build order: schema protections and tests; reserve/settle services; explicit HTTP
execution/reconcile/retry; scoped API; failure/concurrency/restart tests; walkthrough,
independent review and CI. Keep tested commits on the existing branch; no slice-only PR.

Known limits: no periodic recovery worker, no operator force-release for uncertain funds,
no renewed authorization for an in-flight operation after expiry. Lookup remains available
for recovery; otherwise escalate conservatively. No real money or client deployment.
