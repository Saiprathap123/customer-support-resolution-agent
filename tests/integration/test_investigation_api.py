import httpx
import pytest

from app.db.demo_data import demo_id
from app.providers.client import MockProviderClient

pytestmark = pytest.mark.postgres


@pytest.fixture
def provider_requests(monkeypatch):
    calls = []

    def handle(request):
        calls.append(request)
        _, _, tenant, order = request.url.path.split("/")
        return httpx.Response(
            200,
            json={
                "tenant_id": tenant,
                "order_id": order,
                "tracking_reference": "synthetic_tracking_eligible_refund",
                "status": "in_transit",
                "delivered_at": None,
            },
        )

    monkeypatch.setattr(
        "app.api.investigation.MockProviderClient",
        lambda **kwargs: MockProviderClient(transport=httpx.MockTransport(handle)),
    )
    return calls


def test_api_investigation_is_scoped_read_only_and_exposes_conflicts(
    assessment_client, provider_requests
):
    client, case, opened = assessment_client
    url = f"/tickets/{case.ticket_id}/investigation"
    response = client.get(url)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["shipping"]["outcome"] == "conflict"
    assert result["facts"]["payments"][0]["status"] == "captured"
    assert len(provider_requests) == 1 and provider_requests[0].method == "GET"
    assert (
        client.get(f"/tickets/{demo_id('tickets', 'return_in_transit')}/investigation").status_code
        == 404
    )
    assert len(provider_requests) == 1
    opened.clear()
    client.headers["Authorization"] = "Bearer invalid"
    assert client.get(url).status_code == 401 and not opened and len(provider_requests) == 1


def test_invalid_case_metadata_is_a_redacted_conflict(assessment_client, provider_requests, db):
    from app.db.models import Ticket

    client, case, _ = assessment_client
    db.get(Ticket, case.ticket_id).summary = "x" * 4001
    db.flush()
    response = client.get(f"/tickets/{case.ticket_id}/investigation")
    assert response.status_code == 409 and response.json()["error_code"] == "CASE_DATA_INVALID"
    assert not provider_requests and "xxxx" not in response.text
