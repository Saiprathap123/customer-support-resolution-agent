# Mock external providers: durable failures without real money

The product remains FastAPI plus PostgreSQL. One separate local FastAPI simulator stands
in for payment/refund, shipping and ticketing providers. Typed HTTP clients call it;
they have no application database dependency and perform no automatic write retries.
No real provider credentials, network accounts or funds are involved.

The simulator uses a separate SQLite file (`.mock-state/providers.sqlite3`, ignored by
Git). It models external state: PostgreSQL rollback and application restart cannot erase
an accepted refund. Restarting the simulator also preserves its records. Keep the file
when testing recovery; deleting it would destroy the evidence needed for reconciliation.

## Your hands-on setup

No Auth0 dashboard changes or new keys are needed. In the project terminal:

```powershell
uv sync --locked
# Preview; no state file is created.
uv run --locked python -m mock_services.seed_data
# Populate missing fictional provider records, preserving existing operations.
uv run --locked python -m mock_services.seed_data --apply
# Keep this second development server running on loopback only.
uv run --locked uvicorn mock_services.main:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
```

The application API stays at `http://127.0.0.1:8000`; simulator documentation is at
`http://127.0.0.1:8010/docs`. This simulator is an unauthenticated local development
dependency, not a public deployment endpoint. The mock client rejects non-loopback URLs,
redirects and environment proxies. Production provider authentication is future work.

The bootstrap reads the same versioned synthetic records as the application seed. It
loads eight payment facts, shipments and ticket states. Pending payments have zero
captured funds. Repeating bootstrap preserves existing facts/refunds/later ticket updates;
it does not reset or reconcile modified application/provider state. Bootstrap commits
individual provider records, so a partial failure can be safely resumed.

Try a read through the actual HTTP client in another PowerShell terminal:

```powershell
@'
from app.db.demo_data import DEMO_TENANT_ID, demo_id
from app.providers.client import MockProviderClient
with MockProviderClient() as provider:
    shipment = provider.get_shipment(DEMO_TENANT_ID, demo_id("orders", "eligible_refund"))
    print(shipment.model_dump_json(indent=2) if shipment else "Shipment not found")
'@ | uv run --locked python -
```

The primary ticket endpoints are not yet wired to synchronize with this simulator, and
there is no application refund-execution endpoint. Low-level simulator write routes are
test controls, not proof of eligibility or approval. Use the isolated tests below to
exercise financial scenarios until the approved application workflow is built.

## Configure failures

Add variables from `.env.example` to your local `.env`; existing files are not overwritten.
Each mode applies to that provider at startup. Restart the simulator after changes:

| Variable | Operation affected |
| --- | --- |
| `MOCK_PAYMENTS_MODE` | Refund submissions |
| `MOCK_REFUND_LOOKUP_MODE` | Refund status lookup, independently of submissions |
| `MOCK_SHIPPING_MODE` | Shipment lookup |
| `MOCK_TICKETING_MODE` | Ticket update and lookup |

| Mode | Behavior |
| --- | --- |
| `success` | Return the durable result. |
| `delayed_response` | Complete the operation, close its transaction, then delay the response. |
| `timeout` | Wait, return a timeout, and do not perform the operation. The caller still treats a write timeout as uncertain. |
| `duplicate_request` | Invoke the same operation twice. Stable keys prevent duplicate write effects. |
| `provider_error` | Explicitly reject before execution. |
| `uncertain_refund` | Refund submission only: persist success, lose acknowledgment, then recover by key lookup. |

`MOCK_DELAY_SECONDS` defaults to 0.2; `MOCK_TIMEOUT_SECONDS` defaults to 5. Both are bounded
at 30 seconds. The client defaults to a one-second socket timeout. These are per-phase
socket limits, not an end-to-end deadline. A delay exceeding the client's timeout can
leave a committed write with a lost response. Other than uncertainty of a refund write,
unknown outcome is not a selectable shipping/ticketing mode.

## Contracts and guarantees

- Refund requests bind tenant, order, payment reference, currency, integer minor-unit
  amount and stable idempotency key. The same key/payload returns the original receipt;
  altered payload returns a conflict. There is no fresh-key generation inside the client.
  Keys consisting only of `.` or `..` are rejected so URL normalization cannot prevent lookup.
- A serialized provider transaction checks the payment/order match and remaining captured
  balance. Concurrent requests cannot exceed it, including requests with distinct keys.
- Success requires an explicit succeeded status, currency, provider reference and exact
  request fields. Malformed or mismatched receipts are not accepted as financial evidence.
- Timeout/transport errors disclose only stable codes. An unconfirmed write remains
  uncertain; never infer failure or release an application reservation just from timeout.
  Error status/code pairs must match the simulator contract; contradictory or malformed
  responses remain uncertain for writes instead of becoming definitive rejections.
- Refund lookup can return a confirmed point-in-time absence, an uncertain error, or a
  matching durable receipt. Absence is not permission to create a fresh refund key.
- Ticket updates are idempotent per tenant/key. Replaying an older update returns its
  original receipt without replacing a later ticket state. Shipment reads are scoped to
  tenant/order. Provider records contain no customer emails, addresses or credentials.

## Test and code map

```powershell
uv run --locked pytest tests/unit/test_provider_store.py tests/unit/test_mock_api.py tests/unit/test_provider_client.py tests/unit/test_mock_seed.py -q
uv run --locked pytest tests/integration/test_provider_http.py -q
# Requires the existing TEST_DATABASE_URL configuration:
uv run --locked pytest tests/integration/test_provider_independence.py -q
```

Tests use temporary SQLite files, deterministic fault injection and isolated PostgreSQL
schemas. Unit tests inject a sleeper and HTTPX transport so timeout assertions do not
depend on elapsed-time guesses. An integration test starts a real loopback HTTP server;
another proves a PostgreSQL rollback cannot erase separately persisted provider evidence.

- `app/providers/contracts.py`: strict typed payloads, receipts and stable failure codes.
- `app/providers/client.py`: bounded HTTP calls, response verification and no write retry.
- `mock_services/store.py`: independent transactions, provider idempotency and balances.
- `mock_services/main.py`, `behavior.py`, `config.py`: HTTP routes and startup scenarios.
- `mock_services/seed_data.py`: explicit repeatable bootstrap, without resetting state.

These are synthetic emulator guarantees, not tested compatibility with a real payment
processor. Durable workers, application refund reservation/execution/reconciliation and
provider credentials remain future work. Next on this feature branch: deterministic
refund eligibility and proposals. PRs are batched at meaningful workflow checkpoints;
small tested commits and feature-branch CI continue throughout.
