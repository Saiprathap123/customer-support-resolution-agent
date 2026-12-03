from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.demo_data import demo_id
from app.db.models import AccessRole, ActionProposal, WorkflowRun
from app.main import create_app

pytestmark = pytest.mark.postgres


@pytest.fixture
def assessment_client(db, assessment_case, auth_settings, signed_token, jwks_server, monkeypatch):
    connection = db.connection()
    opened = []

    def session(engine):
        opened.append(True)
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr("app.api.dependencies.Session", session)
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token({"role": "reviewer"})
        yield client, assessment_case, opened


def test_preview_is_read_only_and_post_is_replayable(assessment_client, db):
    client, case, _ = assessment_client
    assert client.get(f"/tickets/{case.ticket_id}/eligibility").json()["outcome"] == "eligible"
    assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 0
    payload = {"request_id": str(uuid4())}
    first = client.post(f"/tickets/{case.ticket_id}/assessments", json=payload)
    replay = client.post(f"/tickets/{case.ticket_id}/assessments", json=payload)
    assert first.status_code == 201 and replay.status_code == 200
    assert first.json() == replay.json()
    assert len(first.json()["langfuse_trace_id"]) == 32
    assert first.headers["cache-control"] == "no-store"
    assert client.get(first.headers["location"]).json() == first.json()
    proposal = first.json()["proposal"]
    assert client.get(f"/proposals/{proposal['id']}").json() == proposal
    assert proposal["amount_minor"] == 249900 and proposal["status"] == "pending"
    assert "evidence" not in proposal
    assert db.scalar(select(func.count()).select_from(ActionProposal)) == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"amount_minor": 1},
        {"tenant_id": str(uuid4())},
        {"policy_version": "v2"},
        {"customer_id": str(uuid4())},
    ],
)
def test_financial_and_identity_parameters_are_server_owned(assessment_client, db, extra):
    client, case, _ = assessment_client
    response = client.post(
        f"/tickets/{case.ticket_id}/assessments", json={"request_id": str(uuid4())} | extra
    )
    assert response.status_code == 422
    assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 0


def test_wrong_customer_and_disabled_identity_cannot_assess_or_inspect(assessment_client, db):
    client, case, _ = assessment_client
    result = client.post(
        f"/tickets/{case.ticket_id}/assessments", json={"request_id": str(uuid4())}
    ).json()
    case.binding.customer_id = demo_id("customers", "2")
    db.flush()
    assert client.get(f"/tickets/{case.ticket_id}/eligibility").status_code == 404
    assert client.get(f"/workflow-runs/{result['id']}").status_code == 404
    hidden = client.get(f"/proposals/{result['proposal']['id']}")
    missing = client.get(f"/proposals/{uuid4()}")
    assert hidden.status_code == missing.status_code == 404 and hidden.json() == missing.json()
    case.binding.enabled = False
    db.flush()
    assert client.get(f"/workflow-runs/{result['id']}").status_code == 403


def test_reviewer_can_inspect_but_cannot_create_and_foreign_tenant_is_hidden(assessment_client, db):
    client, case, _ = assessment_client
    request = {"request_id": str(uuid4())}
    first = client.post(f"/tickets/{case.ticket_id}/assessments", json=request).json()
    case.binding.role, case.binding.customer_id = AccessRole.REVIEWER, None
    db.flush()
    assert client.get(f"/workflow-runs/{first['id']}").status_code == 200
    assert client.post(f"/tickets/{case.ticket_id}/assessments", json=request).status_code == 403
    case.binding.tenant_id = uuid4()
    db.flush()
    assert client.get(f"/proposals/{first['proposal']['id']}").status_code == 404


def test_invalid_token_prevents_database_access(assessment_client):
    client, case, opened = assessment_client
    client.headers["Authorization"] = "Bearer invalid"
    assert client.get(f"/tickets/{case.ticket_id}/eligibility").status_code == 401
    assert (
        client.post(
            f"/tickets/{case.ticket_id}/assessments", json={"request_id": str(uuid4())}
        ).status_code
        == 401
    )
    assert not opened
