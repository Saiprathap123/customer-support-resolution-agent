import pytest
from pydantic import ValidationError

from app.agents.contracts import AgentDecision, policy_queries


def test_query_hints_are_short_and_cover_each_supported_category():
    assert policy_queries("refund") == ("captured payment", "return inspection", "refund approval")
    assert policy_queries("order_status") == ("shipment",)
    assert policy_queries("damaged_item") == ("evidence",)


@pytest.mark.parametrize(
    "updates",
    [
        {"action": "execute_refund"},
        {"action": "search_policy", "query": None},
        {"action": "finish", "query": "refund"},
        {"amount_minor": 100},
        {"action": "finish", "query": None, "recommendation": None},
        {"query": "bad\x00text"},
    ],
)
def test_decision_contract_cannot_smuggle_financial_or_incoherent_actions(updates):
    fields = dict(action="search_policy", query="refund", recommendation=None, citation_ids=[])
    with pytest.raises(ValidationError):
        AgentDecision.model_validate(fields | updates)


def test_langchain_tool_schema_exposes_no_ticket_tenant_or_result_count():
    from app.agents.workflow import PolicySearchInput

    assert set(PolicySearchInput.model_json_schema()["properties"]) == {"query"}
    with pytest.raises(ValidationError):
        PolicySearchInput(query="refund", limit=5)
