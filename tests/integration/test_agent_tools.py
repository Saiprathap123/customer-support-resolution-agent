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
