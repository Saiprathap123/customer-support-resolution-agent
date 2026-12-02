# ADR 0010: Durable local HTTP provider simulation

Status: Stage 1 contract, 2026-12-02. User requests small commits and batched PRs.

Use one loopback-only development FastAPI mock server for payment, shipping and ticketing
providers. The product remains a single FastAPI/PostgreSQL application. The mock server
is a local external-system simulator, not a decomposition of the product into microservices.
Its independent SQLite file stores synthetic fixtures, refunds and ticket updates.
Application PostgreSQL rollback/restart cannot erase an accepted provider operation.

Typed HTTP contracts and a synchronous client have bounded socket timeouts, no automatic
write retries, no redirect/proxy following and no database dependency. HTTPX moves from
test-only to runtime. No provider keys, public hosting or real money are involved.

Each provider supports success, delayed response, timeout, duplicate execution and explicit
provider error. Payment refund submission additionally supports uncertain outcome: persist
success, lose the acknowledgment, and reconcile by key. Timeout is simulated without an
accepted write; callers still treat timeout/transport loss as uncertain. Missing lookup
is a point-in-time observation, not authorization to create a fresh key or proof a delayed
request cannot complete. Reads have independently configurable fault modes.

Refund keys are tenant-scoped, stable and bound to the entire exact request. Same key and
payload return the original receipt; changed payload is rejected. Provider-side serialized
transactions enforce matching order/payment/currency and remaining captured funds. These
provider checks complement future application eligibility/approval controls; they do not
replace them. No business API can execute a refund as part of this milestone.

Configuration is environment-only at mock startup. No user-controlled scenario headers or
public mutation/configuration routes. Seed records explicitly from the synthetic dataset;
preserve existing state. Test scenario delays with an injected clock/sleeper; test client
timeout/transport exceptions deterministically, without fragile elapsed-time assertions.

Build order: contracts and durable provider store; HTTP simulation and fault modes; typed
client and failure tests; synthetic bootstrap, packaging, docs and branch CI. Audit and
application ledger remain separate from provider records. No application migration,
approval/eligibility shortcut, model, agent, real integration or PR is introduced here.
Next on this branch: deterministic eligibility/proposals, followed by a batch review PR.
