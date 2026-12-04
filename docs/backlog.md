# Delivery backlog and working agreement

## Collaboration

Keep user-supplied research in [repository references](repository-references.md), with
its relevance and adoption status recorded separately from implemented features.

Before each meaningful milestone, explain what is being built, why it matters, how it
will work, alternatives/tradeoffs, and the evidence required to call it complete. Invite
the user's research and feedback. Execute routine details within agreed scope; discuss
material scope, architecture, or cost changes before adopting them.

For every AI-related component, brief the user before coding: what/why/how, essential
concepts, relevant tradeoffs, hands-on account work and how correctness will be checked.

After each milestone, provide a walkthrough, changed files, verification results,
limitations, and a practical demonstration the user can try. Distinguish planned,
implemented, tested locally, and verified in CI; never report one as another.

## Milestones

### M0: Product and architecture blueprint

- [x] Preserve the original project plan.
- [x] Record the support console and customer form decision.
- [x] Draft product scope and acceptance scenarios.
- [x] Draft component responsibilities and database safety design.
- [x] Discuss the architecture and agree on synthetic business rules.
- [x] Select Faker and Auth0; frontend framework remains deferred until UI implementation.

Exit: shared understanding of scope, business rules, architecture, and acceptance gates.

### M1: Engineering foundation

- [x] Preserve the incomplete draft outside the package; adopt only reviewed foundation code.
- [x] Lock Python/tool versions and dependencies in a clean project.
- [x] Add environment example, local PostgreSQL Compose and setup instructions.
- [x] Establish CI for checks that pass locally and on GitHub's Linux runner.
- [x] Agree on remote Git hosting and publish the repository when authorized.

Exit: a clean checkout can install dependencies and run the initial meaningful checks.

### M2: Deterministic business workflow (Stage 1)

- [x] PostgreSQL schema/migrations for all required tables; supporting seed records follow.
- [x] Tenant-scoped identity bindings, order ownership and reviewer role guard.
      Financial actions must revalidate authority in their own future services.
- [x] Synthetic electronics catalog, customers, orders, payments, deliveries, returns,
      tickets and versioned policies.
- [x] Durable local mock payment, shipping and ticketing contracts/fault scenarios.
      Wiring business operations to these adapters follows in the execution workflow.
- [x] Ticket creation and scoped list/detail APIs with atomic audit evidence.
- [x] Deterministic eligibility, full-order amount calculation and reason codes.
- [x] Replayable assessment runs and immutable bounded proposals with scoped inspection.
- [x] Explicit approval requests, independent reviewer decisions and fresh approval validation.
      Deadline is 24 hours from request; proposal initiator/requester cannot self-review.
- [x] Approved refund execution, durable reservation/idempotency, outcome accounting
      and separate audit evidence with explicit reconciliation/same-key retry APIs.
- [x] Verified ticket synchronization and independent retry after confirmed financial success.
- [x] Logging, error handling and minimal workflow/Langfuse trace-context linking.
- [x] Scoped recorded case facts and a separate provider-backed shipping observation.
- [x] Unit and PostgreSQL integration tests, including duplicate/concurrent execution
      and provider failures; migration checks in CI.

Exit: manually resolve a synthetic case via APIs, prove blocked requests cannot move
money, and recover an uncertain refund with no duplicate. No LLM, RAG, harness,
LangGraph, MCP, Shopify, or OpenTelemetry in this stage.

### M3: AI assistance (Stage 2)

- [ ] Agree on model evaluation cases before selecting the model.
- [x] Frozen retrieval baseline: section-level quality, citation/access checks and repeatability.
      Natural-question baseline is 2/8; improve through evaluated agent query building.
- [x] Scoped lexical policy retrieval with references, effective dates and citation validation.
- [ ] Operator policy ingestion/versioning workflow beyond synthetic seed data.
- [x] Typed read tools with injected identity and service-enforced authorization.
      Explicit agent-to-proposal handoff reuses the deterministic assessment service.
- [x] Read-only harness core: typed calls, injected identity, allowlists and run budgets.
- [x] Bounded hosted model gateway and synthetic smoke test; no automatic retries/fallback.
- [x] Structured agent final output and optional redacted trace export.
- [x] LangChain evidence-selection baseline inside LangGraph state/routing; advisory only.
- [x] Deterministic agent proposal handoff, sealed evidence and successful-request replay.
- [x] Persistent phase checkpoints and explicit resume, with uncertain model replay blocked.
- [x] Evidence-backed proposals and optional agent/tool/retrieval observations in Langfuse.
      Transport is fake-tested; hosted dashboard acceptance requires the user's live check.
- [ ] Add specialist agents only if evaluation supports them.

Exit: produce validated proposals with citations; financial enforcement remains deterministic.

### M4: Reliability and reviewer experience (Stage 3)

- [ ] Support-team console, case details, evidence panel and approval queue.
- [ ] Small customer form, progress view and additional-information flow.
- [ ] Durable worker execution, approval expiry, recovery and reconciliation sweep.
- [ ] Independent ticket-update retry, operational status and failure timelines.
- [ ] Restart, concurrency, stale approval and uncertain-result end-to-end tests.

Exit: demonstrate recovery and reviewer decisions without duplicate financial effects.

### M5: Complete prototype (Stage 4)

- [ ] Around 60 synthetic evaluation cases with held-out cases and expected outcomes.
- [ ] Repeatability checks and controlled live-model evaluations with usage limits.
- [ ] Simulation scenarios, useful metrics and budget/error visibility.
- [ ] Interface checks, end-to-end tests, container build and versioned artifacts.
- [ ] Reproducible documentation and demo of success, refusal and failure recovery.

Exit: another developer can reproduce the reported synthetic results from a clean checkout.

### M6: Client integration and deployment planning

- [ ] Validate merchant needs, data handling, pilot scope and operating budget.
- [ ] Select one real integration; begin read-only and shadow testing.
- [ ] Specify hosting, secret management, backup/restore, access controls and monitoring.
- [ ] Choose demo/staging deployment and then a controlled client rollout.

Exit: a concrete pilot plan based on measured prototype behavior and merchant requirements.

## Git and CI/CD

- Commit the planning baseline separately from untested application code.
- Use small tested commits on a feature branch. Push for CI and remote backup; open a
  batched PR at meaningful workflow checkpoints, rather than for every small update.
  Review and passing CI remain required before merge. Confirmed by the user, 2026-12-02.
- Keep `main` usable at the maturity claimed by its README; planning-only is a valid
  initial state, but not a working application.
- Do not publish a remote repository or choose its visibility without agreement.
- Keep secrets out of Git; use environment variables locally and managed CI secrets later.
- CI grows with actual functionality: lint/package checks, then unit/database/migration
  checks, then AI contracts and interface/end-to-end validation.
- Most automated tests use deterministic mocks. Schedule/manual-trigger live model
  evaluations separately with explicit provider and cost limits.
- CD initially means reproducible versioned artifacts. Automated deployment follows
  the hosting decision; do not create a pipeline that claims to deploy before a target exists.

## Initial feature sequence

After the architecture discussion: reproducible setup and CI; schema/migrations; seed
fixtures; authentication/ownership; tickets and reads; eligibility/proposals; reviewer
decisions; refund reservation/execution/reconciliation; audit/trace integration and
Stage 1 end-to-end validation. Add and run relevant tests throughout each feature.
