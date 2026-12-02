# ADR 0012: Bound human decisions and fixed request expiry

Status: user confirmed 2026-12-02: expiry starts at the approval request, and a different
reviewer identity is required. Keep tested commits on the current batch branch; no PR
for this slice. No refund execution, reservation or provider call is added.

## Contract

- Customer for own case or support within tenant can POST an explicit approval request
  for a pending proposal, supplying its displayed payload hash. Exactly one immutable
  request exists per proposal. Repeat requests return its ID/deadline without extension.
- Expiry is request time + 24 hours, exclusive at the upper boundary: now >= expires_at
  is expired. JWT clock-skew allowance never applies to financial deadlines.
- Only a current enabled reviewer binding in the same tenant may approve/reject. Record
  the server-established binding ID; caller cannot supply identity, amount or expiry.
- The reviewer must differ from both the proposal initiator and approval requester.
  Immutable audit events establish those identities even if a binding's role later
  changes. This separates identities, not proof of separate physical humans/accounts.
- Require the exact displayed proposal hash, supported protected snapshot, current
  coherent financial facts and eligibility. Material changes invalidate the proposal
  and require a new assessment/proposal/request; old authorization is never rewritten.
- Order-first lock order: order, ticket, proposal, approval, current actor binding. Locks
  serialize conflicting decisions; decision replay is allowed only for the original
  reviewer and identical decision/hash, without another audit event or time extension.
- Approval record, proposal/workflow status and redacted audit commit together. Refusal
  transitions (expired/invalidated) commit their evidence before returning a conflict;
  raising inside the transaction must not accidentally roll them back.
- Introduce workflow status approved, distinct from processing/executed. Rejection sets
  rejected; observed expiry sets expired; stale facts set escalated/invalidated. Immutable
  approved/rejected decisions remain historical records even after becoming unusable.
- Queue/list and detail reads are scoped; GETs do not mutate status or audit. Validation
  checks current expiry, reviewer authority, proposal binding and fresh evidence, not
  merely a recorded approved flag. Future execution must repeat validation under its
  own transaction before reserving funds. No spending authority is granted by a GET.

Pending approvals are created explicitly, not retroactively fabricated for earlier runs.
Expired/rejected/invalidated proposals require fresh assessment; no deletion, renewal or
decision overwrite is exposed. Expiry is enforced on access/commands, with no background
sweeper in Stage 1. Current reviewer disablement/role removal makes unexecuted approval
unusable; recorded human decisions are not erased.

## Delivery

Migration for the approved workflow state; typed contracts, request/queue/decision/
validation services and tests; thin FastAPI routes and manual two-identity walkthrough;
full regression/build, independent review and feature-branch CI. Test exact expiry,
ownership/tenant/role/self-review denial, stale evidence, conflicting/concurrent decisions,
replay, revocation, hash tampering and audit rollback. Grant no real user privileges
automatically; the user performs reviewer account/binding setup locally.
