from uuid import uuid4

import pytest

from app.auth.tokens import Identity
from app.harness.runtime import AgentConfig, AgentHarness, BudgetExceeded, RunBudget, ToolViolation


def test_unauthorized_tools_are_rejected_before_database_access():
    opened = []
    runner = AgentHarness(
        AgentConfig(),
        Identity(issuer="https://issuer.example/", subject="test"),
        lambda: opened.append(True),
    )
    with pytest.raises(ToolViolation, match="TOOL_NOT_ALLOWED"):
        runner.run_tool({"name": "execute_refund", "arguments": {"proposal_id": str(uuid4())}})
    assert not opened and runner.budget.steps == 1


def test_model_cannot_supply_identity_or_tenant_parameters():
    runner = AgentHarness(
        AgentConfig(),
        Identity(issuer="https://issuer.example/", subject="test"),
        lambda: pytest.fail("No database access for invalid input"),
    )
    with pytest.raises(ToolViolation, match="INVALID_TOOL_ARGUMENTS"):
        runner.run_tool(
            {
                "name": "read_order",
                "arguments": {
                    "order_id": str(uuid4()),
                    "tenant_id": str(uuid4()),
                },
            }
        )


def test_budgets_reserve_worst_case_before_a_model_call():
    budget = RunBudget(AgentConfig(max_model_calls=1, max_tokens=100, max_cost_microusd=10))
    budget.reserve_model_call(max_tokens=100, max_cost_microusd=10)
    assert budget.model_calls == 1 and budget.reserved_tokens == 100
    with pytest.raises(BudgetExceeded):
        budget.reserve_model_call(max_tokens=1, max_cost_microusd=0)
    assert budget.model_calls == 1


@pytest.mark.parametrize("limit", ["steps", "time", "tokens", "cost"])
def test_each_budget_stops_before_an_extra_action(limit):
    moment = [0.0]
    budget = RunBudget(
        AgentConfig(max_steps=1, max_tokens=10, max_cost_microusd=5, timeout_seconds=1),
        clock=lambda: moment[0],
    )
    if limit == "steps":
        budget.step()
        action = budget.step
    elif limit == "time":
        moment[0] = 1.0
        action = budget.step
    else:

        def action():
            return budget.reserve_model_call(
                max_tokens=11 if limit == "tokens" else 1,
                max_cost_microusd=6 if limit == "cost" else 0,
            )

    with pytest.raises(BudgetExceeded):
        action()


@pytest.mark.parametrize("raw", [None, [], {"name": []}, {"name": 1}])
def test_malformed_model_tool_selection_is_a_typed_refusal(raw):
    runner = AgentHarness(
        AgentConfig(),
        Identity(issuer="https://issuer.example/", subject="test"),
        lambda: pytest.fail("Invalid call opened a database"),
    )
    with pytest.raises(ToolViolation):
        runner.run_tool(raw)


@pytest.mark.parametrize(
    "field,value", [("tenant_id", str(uuid4())), ("effective_at", "2026-01-01"), ("version", "v2")]
)
def test_policy_tool_rejects_model_chosen_authority_before_database(field, value):
    runner = AgentHarness(
        AgentConfig(),
        Identity(issuer="https://issuer.example/", subject="test"),
        lambda: pytest.fail("Invalid search opened database"),
    )
    with pytest.raises(ToolViolation, match="INVALID_TOOL_ARGUMENTS"):
        runner.run_tool(
            {
                "name": "search_policy",
                "arguments": {"ticket_id": str(uuid4()), "query": "refund", field: value},
            }
        )


@pytest.mark.parametrize("field", ["tenant_id", "order_id", "base_url", "customer_id"])
def test_investigation_arguments_cannot_choose_authority_or_provider(field):
    runner = AgentHarness(
        AgentConfig(),
        Identity(issuer="https://issuer.example/", subject="test"),
        lambda: pytest.fail("Invalid tool arguments reached database"),
    )
    with pytest.raises(ToolViolation, match="INVALID_TOOL_ARGUMENTS"):
        runner.run_tool(
            {
                "name": "investigate_ticket",
                "arguments": {"ticket_id": str(uuid4()), field: str(uuid4())},
            }
        )
