import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.demo_data import demo_id
from app.db.models import AccessBinding
from app.harness.runtime import AgentConfig, AgentHarness, ToolViolation

pytestmark = pytest.mark.postgres


def test_harness_reads_use_server_identity_and_recheck_revocation(committed_assessment_case):
    case = committed_assessment_case
    runner = AgentHarness(AgentConfig(), case.identity, lambda: Session(case.engine))
    owned = demo_id("orders", "eligible_refund")
    summary = runner.run_tool({"name": "read_order", "arguments": {"order_id": str(owned)}})
    assert summary.id == owned
    with pytest.raises(ToolViolation, match="RESOURCE_NOT_FOUND"):
        runner.run_tool(
            {
                "name": "read_order",
                "arguments": {
                    "order_id": str(demo_id("orders", "return_in_transit")),
                },
            }
        )
    with Session(case.engine) as db, db.begin():
        db.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        ).enabled = False
    with pytest.raises(ToolViolation, match="ACCESS_DENIED"):
        runner.run_tool({"name": "read_order", "arguments": {"order_id": str(owned)}})


def test_policy_tool_returns_scoped_evidence_and_rechecks_access(committed_assessment_case):
    case = committed_assessment_case
    runner = AgentHarness(AgentConfig(), case.identity, lambda: Session(case.engine))
    call = {
        "name": "search_policy",
        "arguments": {"ticket_id": str(case.ticket_id), "query": "refund approval"},
    }
    result = runner.run_tool(call)
    assert result.passages and result.passages[0].trust_level == "untrusted_policy_text"
    assert runner.budget.model_calls == 0 and runner.budget.steps == 1
    with pytest.raises(ToolViolation, match="RESOURCE_NOT_FOUND"):
        runner.run_tool(
            {
                "name": "search_policy",
                "arguments": {
                    "ticket_id": str(demo_id("tickets", "return_in_transit")),
                    "query": "refund",
                },
            }
        )
    with Session(case.engine) as db, db.begin():
        db.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        ).enabled = False
    with pytest.raises(ToolViolation, match="ACCESS_DENIED"):
        runner.run_tool(call)


@pytest.mark.parametrize("mode", ["success", "timeout", "wrong_identity", "malformed"])
def test_investigation_harness_has_read_only_http_and_fresh_access(committed_assessment_case, mode):
    from uuid import uuid4

    import httpx

    from app.providers.client import MockProviderClient

    case = committed_assessment_case
    sessions, requests = [], []

    def session():
        db = Session(case.engine)
        sessions.append(db)
        return db

    def handle(request):
        assert not sessions[-1].in_transaction()
        assert request.method == "GET" and request.url.path.startswith("/shipping/")
        requests.append(request)
        if mode == "timeout":
            raise httpx.ReadTimeout("private transport diagnostic", request=request)
        if mode == "malformed":
            return httpx.Response(200, content=b"private invalid JSON")
        _, _, tenant, order = request.url.path.split("/")
        return httpx.Response(
            200,
            json={
                "tenant_id": str(uuid4()) if mode == "wrong_identity" else tenant,
                "order_id": order,
                "tracking_reference": "synthetic_tracking_eligible_refund",
                "status": "in_transit",
                "delivered_at": None,
            },
        )

    runner = AgentHarness(
        AgentConfig(),
        case.identity,
        session,
        provider_factory=lambda: MockProviderClient(transport=httpx.MockTransport(handle)),
    )
    call = {"name": "investigate_ticket", "arguments": {"ticket_id": str(case.ticket_id)}}
    result = runner.run_tool(call)
    assert result.shipping.outcome == (
        "conflict"
        if mode == "success"
        else "unavailable"
        if mode == "timeout"
        else "invalid_response"
    )
    assert runner.budget.steps == 1 and runner.budget.model_calls == 0
    assert "private" not in result.model_dump_json() and not sessions[-1].in_transaction()
    with Session(case.engine) as writer, writer.begin():
        writer.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        ).enabled = False
    with pytest.raises(ToolViolation, match="ACCESS_DENIED"):
        runner.run_tool(call)
    assert len(requests) == 1
