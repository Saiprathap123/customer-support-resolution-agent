from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from tests.integration.test_agent_analysis import runner

pytestmark = pytest.mark.postgres


def test_proposal_handoff_api_replays_and_inspects_saved_evidence(
    committed_assessment_case, auth_settings, signed_token, jwks_server, monkeypatch
):
    case = committed_assessment_case
    harness, factory, calls = runner(case)
    monkeypatch.setattr("app.api.agent.Session", lambda engine: Session(case.engine))
    monkeypatch.setattr("app.api.dependencies.Session", lambda engine: Session(case.engine))
    monkeypatch.setattr("app.api.agent.GroqGateway", lambda **kwargs: factory())
    monkeypatch.setattr(
        "app.api.agent.MockProviderClient", lambda **kwargs: harness.provider_factory()
    )
    with TestClient(create_app(auth_settings.model_copy(update={"agent_enabled": True}))) as client:
        url = f"/tickets/{case.ticket_id}/agent-proposals"
        body = {"request_id": str(uuid4())}
        assert client.post(url, json=body).status_code == 401
        client.headers["Authorization"] = "Bearer " + signed_token()
        assert client.post(url, json={**body, "amount_minor": 1}).status_code == 422
        first = client.post(url, json=body)
        assert first.status_code == 201, first.text
        assert len(calls) == 4
        proposal = first.json()["assessment"]["proposal"]
        assert proposal["status"] == "pending"
        replay = client.post(url, json=body)
        assert replay.status_code == 200 and replay.json() == first.json() and len(calls) == 4
        saved = client.get(f"/proposals/{proposal['id']}/agent-evidence")
        assert saved.status_code == 200 and saved.json() == first.json()["evidence"]
        assert saved.headers["cache-control"] == "no-store"
        run_id = first.json()["evidence"]["analysis_id"]
        stored_run = client.get(f"/agent-runs/{run_id}")
        assert stored_run.status_code == 200 and stored_run.json()["status"] == "completed"
        resumed = client.post(f"/agent-runs/{run_id}/resume")
        assert resumed.status_code == 200 and len(calls) == 4
        assert first.json()["assessment"]["langfuse_trace_id"] == stored_run.json()["trace_id"]
        invalid_resume = client.post(
            f"/agent-runs/{run_id}/resume", json={"checkpoint_id": "forged"}
        )
        assert invalid_resume.status_code == 422
    # Historical inspection does not depend on enabling new hosted model calls.
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token()
        assert client.get(f"/proposals/{proposal['id']}/agent-evidence").status_code == 200
        assert client.post(url, json=body).status_code == 503 and len(calls) == 4


def test_agent_endpoint_is_opt_in_and_authenticated(
    committed_assessment_case, auth_settings, signed_token, jwks_server, monkeypatch
):
    case = committed_assessment_case

    def forbidden(**kwargs):
        pytest.fail("Disabled API constructed model gateway")

    monkeypatch.setattr("app.api.agent.GroqGateway", forbidden)
    with TestClient(create_app(auth_settings)) as client:
        url = f"/tickets/{case.ticket_id}/agent-analysis"
        assert client.post(url).status_code == 401
        client.headers["Authorization"] = "Bearer " + signed_token()
        response = client.post(url)
        assert response.status_code == 503 and response.json()["error_code"] == "AGENT_DISABLED"
        assert response.headers["cache-control"] == "no-store"


def test_enabled_api_runs_frameworks_through_injected_server_dependencies(
    committed_assessment_case, auth_settings, signed_token, jwks_server, monkeypatch
):
    case = committed_assessment_case
    harness, factory, calls = runner(case)
    monkeypatch.setattr("app.api.agent.Session", lambda engine: Session(case.engine))
    monkeypatch.setattr("app.api.agent.GroqGateway", lambda **kwargs: factory())
    monkeypatch.setattr(
        "app.api.agent.MockProviderClient", lambda **kwargs: harness.provider_factory()
    )
    with TestClient(create_app(auth_settings.model_copy(update={"agent_enabled": True}))) as client:
        client.headers["Authorization"] = "Bearer " + signed_token()
        response = client.post(f"/tickets/{case.ticket_id}/agent-analysis")
        assert (
            response.status_code == 200 and response.json()["recommendation"] == "request_approval"
        )
        assert len(calls) == 4 and response.headers["cache-control"] == "no-store"
        invalid = client.post(
            f"/tickets/{case.ticket_id}/agent-analysis", json={"tenant_id": "forged"}
        )
        assert invalid.status_code == 422 and len(calls) == 4
