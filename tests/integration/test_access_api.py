from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db.models import AccessBinding, AccessRole
from app.main import create_app

pytestmark = pytest.mark.postgres


@pytest.fixture
def access_client(db, case, auth_settings, jwks_server, signed_token, monkeypatch):
    binding = AccessBinding(
        issuer=f"https://{auth_settings.auth0_domain}/",
        subject="auth0|test-user",
        tenant_id=case.tenant_id,
        role=AccessRole.CUSTOMER,
        customer_id=case.customer.id,
    )
    db.add(binding)
    db.flush()
    opened = []

    def session(engine):
        opened.append(True)
        return nullcontext(db)

    monkeypatch.setattr("app.api.dependencies.Session", session)
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token({"role": "reviewer"})
        yield client, binding, opened


def test_access_context_comes_from_database(access_client, case):
    client, binding, _ = access_client
    response = client.get(
        "/auth/access", headers={"X-Tenant-ID": str(uuid4()), "X-Role": "reviewer"}
    )
    assert response.status_code == 200
    assert response.json() == {
        "binding_id": str(binding.id),
        "tenant_id": str(case.tenant_id),
        "role": "customer",
        "customer_id": str(case.customer.id),
    }
    assert response.headers["cache-control"] == "no-store"


def test_order_read_hides_other_owners_and_missing_orders(access_client, db, case):
    client, binding, _ = access_client
    response = client.get(f"/orders/{case.order.id}")
    assert response.status_code == 200
    assert response.json()["paid_amount_minor"] == 249900
    assert "customer_id" not in response.json()
    assert response.headers["cache-control"] == "no-store"
    binding.customer_id = case.other_customer.id
    db.flush()
    denied = client.get(f"/orders/{case.order.id}")
    missing = client.get(f"/orders/{uuid4()}")
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json()
    assert denied.headers["cache-control"] == "no-store"


def test_disabled_and_unmapped_identity_are_forbidden(access_client, db):
    client, binding, _ = access_client
    binding.enabled = False
    db.flush()
    assert client.get("/auth/access").status_code == 403
    binding.subject = "not-the-signed-in-subject"
    db.flush()
    assert client.get("/auth/access").status_code == 403
    assert client.get("/auth/me").status_code == 200


def test_invalid_token_never_opens_a_database_session(access_client):
    client, _, opened = access_client
    client.headers["Authorization"] = "Bearer invalid"
    for path in ("/auth/access", f"/orders/{uuid4()}"):
        assert client.get(path).status_code == 401
    assert opened == []


def test_provider_key_fetch_occurs_before_database_session(access_client, jwks_server):
    client, _, opened = access_client
    jwks_server.error = TimeoutError("private details")
    assert client.get("/auth/access").status_code == 503
    assert opened == []
