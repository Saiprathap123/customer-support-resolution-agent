from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.db.models import AccessBinding, AccessRole, AuditEvent, Ticket
from app.main import create_app

pytestmark = pytest.mark.postgres


@pytest.fixture
def ticket_client(db, case, auth_settings, signed_token, jwks_server, monkeypatch):
    binding = AccessBinding(
        issuer=f"https://{auth_settings.auth0_domain}/",
        subject="auth0|test-user",
        tenant_id=case.tenant_id,
        role=AccessRole.CUSTOMER,
        customer_id=case.customer.id,
    )
    db.add(binding)
    db.flush()
    connection = db.connection()
    opened = []

    def session(engine):
        opened.append(True)
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr("app.api.dependencies.Session", session)
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token({"role": "reviewer"})
        yield client, binding, opened


def payload(case):
    return {"order_id": str(case.order.id), "category": "refund", "summary": "Returned headphones"}


def test_create_commit_location_and_scoped_reads(ticket_client, case, db):
    client, _, _ = ticket_client
    response = client.post("/tickets", json=payload(case))
    assert response.status_code == 201
    result = response.json()
    assert result["status"] == "open" and result["provider_sync_status"] == "pending"
    assert response.headers["location"] == f"/tickets/{result['id']}"
    assert response.headers["cache-control"] == "no-store"
    assert client.get(response.headers["location"]).json() == result
    page = client.get("/tickets", params={"limit": 1}).json()
    assert len(page["items"]) == 1 and page["has_more"]
    assert client.get("/tickets", params={"status": "resolved"}).json()["items"] == []
    assert db.scalar(select(func.count()).select_from(Ticket)) == 2
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1


def test_missing_and_hidden_ticket_and_order_are_indistinguishable(ticket_client, case, db):
    client, binding, _ = ticket_client
    binding.customer_id = case.other_customer.id
    db.flush()
    assert (
        client.get(f"/tickets/{case.ticket.id}").json() == client.get(f"/tickets/{uuid4()}").json()
    )
    assert client.get(f"/tickets/{case.ticket.id}").status_code == 404
    assert client.get("/tickets").json()["items"] == []
    denied = client.post("/tickets", json=payload(case))
    missing = client.post("/tickets", json=payload(case) | {"order_id": str(uuid4())})
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json()


@pytest.mark.parametrize(
    "changes",
    [
        {"tenant_id": "forged-private-value"},
        {"customer_id": "forged-private-value"},
        {"status": "resolved"},
        {"summary": " "},
        {"summary": "private\x00text"},
        {"summary": "private" * 700},
        {"category": "approve"},
    ],
)
def test_invalid_body_is_redacted_and_never_written(ticket_client, case, db, changes):
    client, _, _ = ticket_client
    response = client.post("/tickets", json=payload(case) | changes)
    assert response.status_code == 422
    assert response.json()["error_code"] == "INVALID_REQUEST"
    assert "private" not in response.text
    assert db.scalar(select(func.count()).select_from(Ticket)) == 1


@pytest.mark.parametrize(
    "params",
    [{"limit": 101}, {"offset": -1}, {"status": "approved"}, {"tenant_id": "forged-private-value"}],
)
def test_invalid_query_is_rejected(ticket_client, params):
    client, _, _ = ticket_client
    response = client.get("/tickets", params=params)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"


def test_unknown_or_disabled_access_cannot_create(ticket_client, case, db):
    client, binding, _ = ticket_client
    binding.enabled = False
    db.flush()
    assert client.post("/tickets", json=payload(case)).status_code == 403
    binding.subject = "different-user"
    db.flush()
    assert client.post("/tickets", json=payload(case)).status_code == 403


def test_invalid_authentication_never_opens_session(ticket_client, case):
    client, _, opened = ticket_client
    client.headers["Authorization"] = "Bearer invalid"
    assert client.post("/tickets", json=payload(case)).status_code == 401
    assert client.get("/tickets").status_code == 401
    assert client.get(f"/tickets/{case.ticket.id}").status_code == 401
    assert not opened


@pytest.mark.parametrize(
    "role,create_status", [(AccessRole.SUPPORT, 201), (AccessRole.REVIEWER, 403)]
)
def test_staff_read_and_creation_roles_remain_tenant_scoped(
    ticket_client, case, db, role, create_status
):
    client, binding, _ = ticket_client
    binding.role, binding.customer_id = role, None
    db.flush()
    assert client.get(f"/tickets/{case.ticket.id}").status_code == 200
    assert client.post("/tickets", json=payload(case)).status_code == create_status
    binding.tenant_id = uuid4()
    db.flush()
    assert client.get(f"/tickets/{case.ticket.id}").status_code == 404
    assert client.get("/tickets").json()["items"] == []


def test_invalid_path_does_not_echo_input(ticket_client):
    client, _, _ = ticket_client
    response = client.get("/tickets/private-invalid-value")
    assert response.status_code == 422
    assert "private-invalid-value" not in response.text


def test_http_audit_failure_rolls_back_ticket(ticket_client, case, db):
    client, _, _ = ticket_client

    def invalidate_audit(session, flush_context, instances):
        for row in session.new:
            if isinstance(row, AuditEvent):
                row.actor = None

    event.listen(Session, "before_flush", invalidate_audit)
    try:
        response = client.post("/tickets", json=payload(case))
    finally:
        event.remove(Session, "before_flush", invalidate_audit)
    assert response.status_code == 503
    assert response.json()["error_code"] == "DATABASE_UNAVAILABLE"
    assert response.json()["retryable"] is False
    assert "headphones" not in response.text
    assert db.scalar(select(func.count()).select_from(Ticket)) == 1
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0
