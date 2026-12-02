from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AccessBinding, AccessRole, ActionProposal, Approval, AuditEvent, Order
from app.main import create_app
from app.schemas.assessments import AssessmentRequest
from app.services.assessments import assess_ticket

pytestmark = pytest.mark.postgres


@pytest.fixture
def approval_client(db, assessment_case, auth_settings, signed_token, jwks_server, monkeypatch):
    case = assessment_case
    proposal = assess_ticket(
        db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
    ).view.proposal
    db.add(
        AccessBinding(
            tenant_id=case.tenant_id,
            issuer=case.identity.issuer,
            subject="auth0|reviewer",
            role=AccessRole.REVIEWER,
        )
    )
    db.flush()
    connection = db.connection()
    clock = SimpleNamespace(now=case.now)
    monkeypatch.setattr("app.services.approvals.utc_now", lambda: clock.now)
    monkeypatch.setattr(
        "app.api.dependencies.Session",
        lambda engine: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token()
        yield client, case, proposal, clock


def request(client, proposal):
    return client.post(
        f"/proposals/{proposal.id}/approval-requests",
        json={
            "expected_payload_hash": proposal.payload_hash,
        },
    )


def test_request_review_and_validation_are_separate_from_execution(
    approval_client, signed_token, db
):
    client, case, proposal, clock = approval_client
    first = request(client, proposal)
    assert first.status_code == 201
    pending = first.json()
    assert request(client, proposal).status_code == 200
    assert client.get(first.headers["location"]).json() == pending
    command = {"expected_payload_hash": proposal.payload_hash, "decision": "approved"}
    path = f"/approvals/{pending['id']}"
    assert client.post(path + "/decision", json=command).status_code == 403
    assert client.get("/approvals").status_code == 403
    client.headers["Authorization"] = "Bearer " + signed_token({"sub": "auth0|reviewer"})
    assert client.get("/approvals").json()["items"] == [pending]
    clock.now += timedelta(hours=20)
    approved = client.post(path + "/decision", json=command)
    assert approved.status_code == 200 and approved.json()["state"] == "approved"
    assert approved.json()["expires_at"] == pending["expires_at"]
    assert client.post(path + "/decision", json=command).json() == approved.json()
    assert client.get(path + "/validation").json() == {
        "valid": True,
        "reason_code": "APPROVAL_VALID",
    }
    assert client.get("/approvals").json()["items"] == []
    assert client.get(path).headers["cache-control"] == "no-store"
    assert db.get(Order, case.order_id).reserved_amount_minor == 0
    assert db.get(Order, case.order_id).refunded_amount_minor == 0


@pytest.mark.parametrize("failure", ["expired", "stale"])
def test_conflict_commits_invalidation_and_audit_before_http_409(
    approval_client, signed_token, db, failure
):
    client, case, proposal, clock = approval_client
    pending = request(client, proposal).json()
    if failure == "expired":
        clock.now += timedelta(hours=24)
    else:
        db.get(Order, case.order_id).reserved_amount_minor = 1
        db.flush()
    client.headers["Authorization"] = "Bearer " + signed_token({"sub": "auth0|reviewer"})
    path = f"/approvals/{pending['id']}"
    response = client.post(
        path + "/decision",
        json={
            "expected_payload_hash": proposal.payload_hash,
            "decision": "approved",
        },
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == (
        "APPROVAL_EXPIRED" if failure == "expired" else "PROPOSAL_STALE"
    )
    assert client.get(path).json()["state"] == (
        "expired" if failure == "expired" else "invalidated"
    )
    db.expire_all()
    assert db.get(ActionProposal, proposal.id).status.value == (
        "expired" if failure == "expired" else "invalidated"
    )
    assert db.get(Approval, pending["id"]).decision.value == "pending"
    assert (
        db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.event_type
                == ("approval_expired" if failure == "expired" else "proposal_invalidated")
            )
        )
        == 1
    )


@pytest.mark.parametrize(
    "extra",
    [{"amount_minor": 1}, {"expires_at": "2099-01-01"}, {"reviewer_binding_id": str(uuid4())}],
)
def test_request_cannot_supply_financial_or_authority_fields(approval_client, extra):
    client, _, proposal, _ = approval_client
    response = client.post(
        f"/proposals/{proposal.id}/approval-requests",
        json={
            "expected_payload_hash": proposal.payload_hash,
            **extra,
        },
    )
    assert response.status_code == 422
