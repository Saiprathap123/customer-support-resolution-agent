# ADR 0011: Deterministic eligibility and immutable assessment proposals

Status: Stage 1 implementation contract, 2026-12-02. Implements accepted ADR 0002;
no statutory/real-merchant policy is inferred. Keep tested commits on the current batch
branch; do not open a PR for each slice.

## Exact synthetic rules

Support the registered `refund/v1` policy in deterministic code: a 30-day elapsed UTC
window and 1000000-paise inclusive execution cap. Policy documents are selected by the
confirmed delivery timestamp: effective_from inclusive, effective_to exclusive. Missing,
overlapping or unregistered versions fail closed to manual review. Text is not parsed
into executable financial rules; adding a rule version requires reviewed code/tests.

Require delivered order/delivery with matching timestamps; exactly one captured payment
matching order amount/currency; nonempty line totals summing to the paid order amount;
whole-order return requested at or after delivery and at or before delivery + 30 days,
received at/after the request and inspection passed. Order-item paid_amount_minor is a
line total, including quantity, not a unit price. Reject inconsistent/future evidence.
Existing refunded amounts block a second full refund; reservations and non-failed refund
operations block new proposals while outcomes are unresolved.

Above-cap cases may be financially eligible but require manual escalation; they do not
receive an executable proposal. Missing evidence means awaiting information, failed
inspection/late return means ineligible, and inconsistent data means escalation. Damaged
claims require human review; order-status tickets do not become refund proposals.
No new damage-evidence storage or exception policy is invented.

A Return row represents a whole-order return in this prototype; partial quantities cannot
be represented or submitted. The policy lookup loads at most two active candidates:
two already establish ambiguity and prohibit a proposal.

## API and persistence

- GET /tickets/{id}/eligibility: read-only, current DB evidence, all permitted readers.
- POST /tickets/{id}/assessments: customer for own case or support within tenant;
  reviewers inspect only. Body accepts a request_id UUID, no identity/amount/policy fields.
- GET /workflow-runs/{id} and GET /proposals/{id}: scoped historical inspection.
- A request ID is scoped to tenant/ticket. Its deterministic run UUID makes replay return
  the original stored assessment, including the original proposal, rather than silently
  changing financial evidence. New request ID means a new assessment. Order-then-ticket
  row locking serializes creation/replay; future execution uses the same order-first rule.
- Persist workflow, normalized eligibility output and redacted audit evidence atomically.
- Load all financial facts in one PostgreSQL statement snapshot. Parent order/ticket
  locks serialize assessment writes but do not serialize unrelated child-fact updates;
  separate READ COMMITTED statements must not be combined into an eligibility proof.
  Eligible bounded cases additionally get one pending immutable ActionProposal containing
  the exact full-order action, versioned facts/rules and SHA-256 evidence/payload hashes.
- The snapshot excludes complaint text, customer contacts and raw policy chunks. A digest
  of policy chunks captures text changes without implementing retrieval. The protected
  proposal payload, not mutable workflow metadata, will be the financial evidence source.
- No ticket status is changed, pending Approval is created, money reserved or provider
  called. Approval lifetime/decision validation and execution are the next commit groups.
  A pending proposal is not an approved or funded refund.

Preview/proposal eligibility describes recorded evidence at assessment time; facts may
change later. Execution must freshly revalidate authority, policy, balance, approval and
the protected evidence snapshot in its own transaction. This slice is not that guarantee.
Replaying an old request returns historical data even after facts change; fresh preview
or a new request shows current eligibility. Unsupported legacy outputs return a redacted
conflict rather than being interpreted as valid financial evidence.

## Build order and verification

Pure typed facts/rules and boundary tests; scoped fact loading and transactional run/
proposal persistence; signed-token HTTP APIs and audit/idempotency tests; documentation,
full regression/build, independent review and branch CI. No migration, dependency,
provider integration, LLM, LangGraph or agent harness is required.
