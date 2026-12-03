from uuid import uuid4

import pytest

pytestmark = pytest.mark.postgres


def test_policy_search_endpoint_is_authenticated_scoped_and_read_only(assessment_client, db):
    client, case, opened = assessment_client
    url = f"/tickets/{case.ticket_id}/policy-search"
    result = client.post(url, json={"query": "refund approval"})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["passages"][0]["trust_level"] == "untrusted_policy_text"
    assert client.post(url, json={"query": "refund", "tenant_id": str(uuid4())}).status_code == 422
    case.binding.customer_id = None
    from app.db.models import AccessRole

    case.binding.role, case.binding.tenant_id = AccessRole.SUPPORT, uuid4()
    db.flush()
    hidden = client.post(url, json={"query": "refund"})
    missing = client.post(f"/tickets/{uuid4()}/policy-search", json={"query": "refund"})
    assert hidden.status_code == missing.status_code == 404 and hidden.json() == missing.json()
    opened.clear()
    client.headers["Authorization"] = "Bearer invalid"
    assert client.post(url, json={"query": "refund"}).status_code == 401 and not opened


def test_invalid_stored_policy_metadata_is_a_redacted_conflict(assessment_client, db):
    from sqlalchemy import select

    from app.db.models import PolicyDocument

    client, case, _ = assessment_client
    doc = db.scalar(select(PolicyDocument).where(PolicyDocument.name == "refund"))
    doc.source_uri = ""
    db.flush()
    result = client.post(
        f"/tickets/{case.ticket_id}/policy-search", json={"query": "refund approval"}
    )
    assert result.status_code == 409 and result.json()["error_code"] == "POLICY_DATA_INVALID"
    assert "content" not in result.text and result.headers["cache-control"] == "no-store"
