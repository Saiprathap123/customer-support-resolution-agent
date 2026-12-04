# ADR 0019: Deterministic, replayable handoff from analysis to refund proposal

2026-12-03: extend the advisory baseline with an explicit proposal-creation endpoint.

- POST /tickets/{id}/agent-proposals accepts only request_id. The server runs analysis;
  never accept caller-supplied analysis, amount, eligibility or citations. Keep the
  existing advisory analysis endpoint read-only. AGENT_ENABLED still gates new runs.
- Customer/support write authority is checked before model work and at commit. Reviewer
  accounts can inspect evidence but cannot create proposals. Ownership/tenant checks
  remain service-enforced; the model has no financial execution tool.
- Request IDs are namespaced by tenant, ticket and initiating binding. Successful
  replays return the current existing assessment and its original source evidence,
  without model/provider calls. Failed/blocked analyses are not cached. Concurrent
  attempts may duplicate model work, but cannot duplicate the committed proposal;
  a serialization/unique-key race returns an explicit retryable conflict.
- No DB transaction spans analysis/model/provider HTTP. A short SERIALIZABLE final
  transaction calls the existing assessment service, rechecks the complete financial
  facts hash from final graph validation, case context, eligibility and exact citations.
  It rolls back entirely on any mismatch. Preserve the established order/ticket-first
  lock order; lock the current actor before commit.
- Financial amounts, policy version, protected payload, proposal hash and approval
  behavior remain determined by existing services. No approval is requested or granted
  by this handoff, and no funds are reserved or sent.
- Persist typed source/citation snapshots in workflow config at creation, with no raw
  complaint or private model reasoning. A separate append-only audit event binds the
  evidence digest to the exact proposal payload hash. Evidence inspection verifies
  that seal and uses current proposal ownership. Do not treat observability as audit.
- Reuse existing tables; no new service or migration. Persisting a handoff is not
  durable LangGraph checkpoint/resume. Langfuse spans and background recovery remain
  separate milestones.
