# From agent evidence to a reviewable refund proposal

The advisory endpoint stays read-only. A separate, explicit command runs that same
LangChain/LangGraph analysis and asks deterministic services to create a proposal.
The model cannot choose the refund amount, grant approval or execute a payment.

```mermaid
flowchart LR
    A[Authenticated customer or support] --> B[Bounded agent analysis]
    B --> C[Fresh deterministic checks]
    C -->|Changed or invalid evidence| D[Rollback and report conflict]
    C --> E[Pending proposal plus sealed evidence]
    E --> F[Separate approval request]
    F --> G[Independent reviewer]
    G --> H[Existing deterministic execution flow]
```

Start PostgreSQL, seed data, the mock provider and API as described in the
[first-agent walkthrough](first-agent.md). Keep your Groq key in ignored `.env` and set
`AGENT_ENABLED=true` for controlled synthetic testing. Authorize in `/docs` with a login
explicitly bound to the eligible-refund customer or a support identity.

1. POST `/tickets/{ticket_id}/agent-proposals` with a UUID you generate once:

   ```json
   {"request_id": "29e0ac60-bff1-4884-9856-5c3e545c34d0"}
   ```

2. A successful creation returns 201, `PROPOSAL_REQUIRES_APPROVAL`, an assessment and a
   pending proposal. Its amount comes from existing financial code. The evidence includes
   three verified refund-policy sections, model/prompt usage metadata and snapshot hashes.
   It excludes the raw complaint and private model reasoning.
3. Repeat the same command and UUID after a lost response: 200 returns the current stored
   assessment and original evidence, without another model or provider call. The key is
   scoped to the initiating database binding, tenant and ticket, separate from manual
   assessment keys. Changing the UUID starts a new analysis; it is not a recovery method.
4. GET `/proposals/{proposal_id}/agent-evidence` to inspect the original evidence. Customer
   ownership and current tenant permissions still apply. Reviewers can inspect evidence
   but cannot initiate this proposal command. Historical evidence remains readable with
   agent execution disabled; it does not establish present-day refund eligibility.
5. Continue with the existing [approval walkthrough](approval-walkthrough.md) using the
   proposal ID. Approval must be requested separately, requires a different reviewer
   identity, and expires 24 hours from the approval request. Payment execution remains
   a separate deterministic command.

Non-refund recommendations and failed analysis return 200 with no assessment or evidence;
their reason code explains the blocked handoff. These attempts are not cached. They may
consume another model budget if repeated. Missing authentication returns 401; invalid
business access returns 403/404. Caller-supplied amounts, analysis and citations are rejected.

Between analysis and commit, a short SERIALIZABLE transaction rechecks ownership, current
write authority, case facts, the complete financial snapshot, eligibility and exact policy
citations. No transaction stays open during model/provider HTTP. A mismatch rolls back the
assessment, proposal and audit rows together and returns a retryable 409. Concurrent identical
requests produce one committed proposal, though they may duplicate model work; a database
serialization race can return `HANDOFF_RETRY`; retry that conflict with the same request
ID. A durable completed analysis with `HANDOFF_EVIDENCE_CHANGED` needs inspection of the
changed facts and a new analysis request UUID; replay preserves its historical result.

The workflow stores source evidence at creation. An append-only audit event binds its hash
to the immutable proposal payload hash. Inspection validates this seal and returns 409 for
missing or altered evidence. Audit evidence is separate from observability. Manual proposals
have no agent source record and return `AGENT_EVIDENCE_INVALID` on this endpoint.

This synchronous prototype command now uses [durable analysis and optional Langfuse
tracing](durable-agent-and-tracing.md). Repeating the request UUID can recover saved analysis;
uncertain model phases are blocked instead of silently repeated. Completed blocked analyses
are cached by the durable API, though the standalone handoff service does not cache them.
Background resume, automatic approval requests, aggregate spend limits, operator policy
ingestion and live payment integration remain pending. Langfuse credentials are optional;
the existing Groq key remains sufficient for analysis.
