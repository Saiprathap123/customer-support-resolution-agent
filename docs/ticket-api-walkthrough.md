# Ticket creation and inspection

This feature records a customer's issue and lets permitted users inspect it. A ticket
with category `refund` is a request for investigation, not financial eligibility or an
approved refund. No provider call, workflow run, proposal or payment operation starts.

## How the pieces work

1. Shared API dependencies verify the Auth0 token before opening a database session.
2. The ticket service reads the current database access binding and checks the order's
   tenant/customer ownership. Token role claims and request identity fields grant nothing.
3. The creation route starts a database transaction. The service inserts the ticket and
   a redacted audit event; both commit together. No transaction spans a network call.
4. Reads use the same tenant/customer scope. Hidden and missing ticket IDs both return
   the same 404. API responses contain no customer email or payment reference.

| Caller role | Create | List and inspect |
| --- | --- | --- |
| customer | Own orders | Own tickets |
| support | Orders within own tenant | Tickets within own tenant |
| reviewer | Denied | Tickets within own tenant |
| Unknown/disabled binding | Denied | Denied |

Reviewer write access is not implied by its read or future approval responsibility.
No new Auth0 scope or dashboard configuration is needed; database roles decide access.

## Try it yourself

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --locked alembic upgrade head
uv run --locked python -m scripts.seed_data --apply
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

This feature adds no migration; upgrading ensures the preceding ownership migration is
present. Do not reset the database. Seed reruns preserve existing records and bindings.

Open `/docs` and authorize through Auth0. Check `/auth/access`: it must return an enabled
customer or support binding. If it returns 403, follow the
[ownership exercise](ownership-walkthrough.md) to explicitly provision your login.

Use an order ID permitted by `GET /orders/{order_id}`. For a customer, it must be that
customer's order. In `POST /tickets`, use:

```json
{
  "order_id": "REPLACE_WITH_YOUR_PERMITTED_ORDER_UUID",
  "category": "refund",
  "summary": "I returned my headphones and would like an update on my refund."
}
```

Replace the placeholder with a UUID before executing. Expect **201**, status `open`,
provider sync `pending`, and a `Location` header pointing to `/tickets/{new_id}`. Copy
the returned ID into `GET /tickets/{ticket_id}`; expect the same permitted ticket.

Try `GET /tickets` with `limit=2`, `offset=0`, then `offset=2`. Optional filters are
`status`, `category` and `order_id`. A filter narrows your authorized records; it does
not grant access to another customer or tenant. `has_more` means more scoped results
exist beyond this page. Limits: 1–100 items and offsets 0–10000. Default page size: 20.
Ordering is newest creation timestamp first, then descending ID for ties. Pages do not
form a snapshot; concurrent inserts can shift offsets. Larger datasets will need cursor
pagination/search before relaxing the offset cap.

To prove refusal, use another customer's order in POST: expect **404** and no ticket.
Another customer's ticket ID also returns **404**, as does a random UUID. Try adding
`customer_id`, `tenant_id` or `status` to the body: expect **422**. Those fields are
server-owned and cannot be used to impersonate someone or resolve a ticket.

## Validation, errors and retry behavior

Categories: `order_status`, `refund`, `damaged_item`. Summary is stripped plain text,
1–4000 characters; NUL characters are rejected because PostgreSQL cannot store them.
Extra body/query fields, malformed IDs and invalid filters are
rejected. Summaries are stored as text, not interpreted as HTML or instructions.
Any future frontend must render them as text.

Errors use the existing success/error_code/retryable/message envelope. Request-validation
errors across the API now use **422 / INVALID_REQUEST**, without echoing inputs. Order
path validation is documented with the same schema. Protected ticket responses/errors
are `Cache-Control: no-store`. Body decoding failures can return typed 400 before schema
validation; routing failures such as 404/405 also use a redacted error envelope and
preserve required headers such as `Allow`.

Database failures return 503. GET failures may be retried; unsafe writes are marked
`retryable=false`. Ticket creation is not idempotent: submitting the same valid body
twice creates two tickets. After an uncertain POST result, inspect your scoped list
before deciding whether to submit again. A lost commit acknowledgment can mean the
ticket exists even though the request failed. Financial idempotency will be implemented
separately for refund operations; it must not be inferred from ticket creation.

The audit event records a binding actor, ticket/order IDs and category; it does not
copy the complaint or token. If the audit insert fails, the ticket is rolled back.
No successful response is returned until the creation transaction has committed.

## Files and verification

- `app/api/dependencies.py`: shared token verification and session lifetime.
- `app/api/tickets.py`: typed HTTP routes and transaction boundary.
- `app/schemas/tickets.py`: creation, query, detail and page contracts.
- `app/services/tickets.py`: deterministic ownership, reads, creation and audit rules.
- `tests/unit/test_ticket*.py`, `tests/integration/test_ticket*.py`: validation, signed
  JWT HTTP requests, tenant/owner/role refusal, pagination, DB errors and atomic rollback.

Tests use temporary PostgreSQL schemas and in-memory RSA keys. The HTTP transaction
tests use separate ORM sessions joined to an outer test transaction with savepoints,
so route commits are exercised without retaining test records in the application DB.

Current limits: no status/owner edit or delete route, provider sync, files, notifications,
ticket idempotency or financial decisions. Existing seeded tickets remain available
within the caller's scope. Next: configurable mock provider contracts, followed by
deterministic eligibility and proposals. No LLM or agent work is introduced here.

References: [FastAPI query models](https://fastapi.tiangolo.com/tutorial/query-param-models/),
[SQLAlchemy transaction test isolation](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites).
