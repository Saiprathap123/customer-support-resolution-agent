# ADR 0008: Explicit identity bindings and scoped reads

Status: implementation contract for the authorized Stage 1 access-control slice,
2026-12-02. Builds on Auth0 PR #5; seed PR #4 remains independent.

## What and why

Authentication proves an issuer/subject pair. A new `access_bindings` table maps that
pair to exactly one tenant and one role: customer, support or reviewer. Customer
bindings require a customer in the same tenant; staff bindings have no customer ID.
Unknown or disabled bindings receive 403. Never infer access from email, Google login,
token role claims, request headers, or `customers.external_auth_subject`. That existing
field remains fixture metadata; this explicit binding is the authorization authority.

One identity belongs to one tenant/role in this prototype. Multiple memberships and
role combinations require a later explicit design; ambiguous tenant selection is not
accepted from callers. Support and reviewer roles may read tenant orders; only reviewer
passes the reusable reviewer guard. No financial endpoint is introduced here.

## Implementation sequence and acceptance

1. Add schema/migration and database constraint tests. Add nullable audit run ID so
   administrative access events do not require a fabricated workflow. Existing audit
   append-only triggers remain in force. Downgrade refuses to discard runless evidence.
2. Add typed access context and deterministic service functions. Resolve current
   binding from verified issuer/subject every request. Scope order queries by tenant,
   and additionally by owner for customers. Missing and inaccessible orders both 404.
3. Reuse the existing verified-identity dependency. `GET /auth/access` exposes only the
   caller's binding; `GET /orders/{order_id}` exposes a minimal allowed order summary.
   Verify the token before opening a database session/JWKS calls never hold DB transactions.
4. Add a local operator CLI for explicit grant and disable actions. Default preview;
   `--apply` commits. Existing identity cannot be silently rebound or elevated. Writes
   and redacted audit evidence commit together. No signup grants, public provisioning
   endpoint, real account binding or staff promotion is performed automatically.
5. Test customer isolation, cross-tenant staff isolation, reviewer guard, unknown and
   disabled identities, forged caller headers, migration round trips and provider/DB
   error contracts; document a hands-on customer binding demo and submit a reviewed PR.

Audit records use the local CLI actor `operator_cli`, an operational provenance marker
within the trusted local DB-admin boundary, not cryptographic administrator identity.
Production provisioning must authenticate operators. Role changes/re-enablement and
multi-tenant memberships are deliberately not supported by the initial CLI.

## Threat boundaries and limits

The browser controls IDs/headers/token claims, never bindings. Grants require trusted
local database access. Composite foreign keys protect tenant/customer correspondence;
immutable typed contexts carry only DB-established authority. Services derive scope
from freshly loaded bindings, not an object supplied by HTTP callers. Disablement
takes effect on the next authorization query; in-flight read requests can finish.
Future approval/execution services must revalidate current reviewer authority and
financial conditions within their own transactions; this read slice is not financial
authorization or execution.

No business data is auto-created on login, no tokens are stored, and no RLS claim is
made. PostgreSQL constraints and service query scoping are complementary controls.
