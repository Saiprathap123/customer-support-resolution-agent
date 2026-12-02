# From verified login to permitted business access

Auth0 answers who signed in. Our database decides which tenant, customer and role that
identity belongs to. A successful `/auth/me` response does not grant business access.

## What is implemented

`access_bindings` stores issuer, subject, tenant, role, optional customer and enabled
status. A unique issuer/subject pair has one membership in this prototype:

| Role | Customer binding | Order reads | Reviewer guard |
| --- | --- | --- | --- |
| customer | Required, same tenant | Own orders only | Denied |
| support | None | Orders within own tenant | Denied |
| reviewer | None | Orders within own tenant | Allowed |

The reviewer guard is a reusable authorization check, not approval validation or
permission to execute a refund. No financial endpoint exists in this slice.

- `GET /auth/me`: verified identity, unchanged; does not need a DB membership.
- `GET /auth/access`: your DB-established binding; 403 if unknown or disabled.
- `GET /orders/{order_id}`: minimal order summary with integer minor-unit amounts;
  404 for both missing and inaccessible orders. No emails, addresses or payment references.

The API ignores role/tenant headers and token role claims as authority. It queries the
binding on every business request. The existing `customers.external_auth_subject` field
is fixture metadata; it is not a fallback or an automatic identity match.

## Your hands-on exercise

After this feature is available locally, restart the API after migrations. Keep the
existing Auth0 `.env` settings; no additional Auth0 dashboard permissions are needed.

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
```

Sign in through `/docs` and call `/auth/me`. Copy only its **subject**, not a bearer
token. Before provisioning, `/auth/access` should return **403**. This proves login
does not automatically grant business privileges.

Inspect the synthetic IDs without exposing customer emails or tokens:

```powershell
docker compose exec -T postgres psql -U support -d support -c "SELECT tenant_id, id AS customer_id, external_auth_subject FROM customers ORDER BY external_auth_subject;"
```

Choose the row with fixture subject `demo:customer:1` and use its tenant/customer UUIDs.
The fixture subject is not your real login subject; the explicit binding joins the two.
Replace the placeholders below. PowerShell requires quotes around Google subjects
containing `|`. Preview first:

```powershell
uv run --locked python -m app.auth.manage_access --subject "YOUR_SUBJECT" --tenant-id TENANT_UUID --role customer --customer-id CUSTOMER_UUID
```

Preview validates syntax/configuration but does not connect to the database or confirm
customer existence. Read the preview, then repeat with `--apply` to commit the grant
and its audit event atomically:

```powershell
uv run --locked python -m app.auth.manage_access --subject "YOUR_SUBJECT" --tenant-id TENANT_UUID --role customer --customer-id CUSTOMER_UUID --apply
```

Call `/auth/access` again: expect 200 with the selected tenant/customer and `customer`
role. Find two order IDs, one owned by that customer and one by another:

```powershell
docker compose exec -T postgres psql -U support -d support -c "SELECT id AS order_id, customer_id FROM orders ORDER BY customer_id, id;"
```

Try `/orders/{order_id}` for each. Your customer's order should return **200** and the
other customer's order **404**. A random UUID also returns the same 404 response.

To disable the same membership, repeat its exact arguments with `--disable --apply`.
The next `/auth/access` or order request returns **403**, while `/auth/me` still returns
200 until its token expires. This distinguishes authentication from business access.
The CLI deliberately cannot re-enable, rebind or elevate an existing identity. Use a
dedicated test identity for the disable exercise if you need the first identity later.

## Operator and audit boundaries

The CLI is an explicit trusted local operator action, not a public signup endpoint.
It also supports `support` and `reviewer` grants without `--customer-id`; granting those
roles requires the operator to decide that access is appropriate. No roles or real-user
bindings are created by seeding or by this feature's implementation.

Repeated identical grants/disables produce no duplicate audit event. A conflicting
binding is rejected. Concurrent first grants are protected by database uniqueness;
one may fail safely, and the same command can be rerun. There is no automatic retry of
changes or automatic privilege escalation.

Access writes and redacted audit events share a transaction. Events contain binding
ID and role, not tokens or raw subject/email. `operator_cli` identifies the local admin
tool; it does not prove which human used the computer. Audit `run_id` is now nullable
for security administration outside a workflow. Append-only triggers remain active;
downgrading past this migration fails if runless evidence would be incompatible.

## Files and limits

- `app/auth/access.py`: typed contexts, current membership lookup and scoped reads.
- `app/auth/provision.py`: grant/disable invariants and audit evidence.
- `app/auth/manage_access.py`: preview/apply command and redacted errors.
- `app/api/dependencies.py`: shared verification before database session creation.
- `app/api/auth.py`: authenticated identity/access/order HTTP adapters.
- `migrations/versions/0002_access_bindings.py`: explicit schema change.
- `tests/integration/test_access*.py`, `test_provision.py`: real PostgreSQL constraints,
  signed-token HTTP paths, ownership denial, revocation and audit rollback checks.

This prototype uses one tenant/role per identity, application query scoping and trusted
local provisioning. Production operator authentication, RLS, multiple memberships and
role administration need separate designs. In-flight reads can finish after a concurrent
disable; later financial operations must revalidate authority inside their transaction.

The [ticket API](ticket-api-walkthrough.md) reuses these ownership checks. Provider mocks,
eligibility, proposals and human approval follow. Stage 1 still has no agents or LLM calls.
