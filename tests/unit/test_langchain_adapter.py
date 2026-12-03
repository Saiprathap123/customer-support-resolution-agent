import asyncio

import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from app.agents.contracts import AgentDecision
from app.agents.model import BoundedChatModel
from app.harness.runtime import AgentConfig, RunBudget
from app.schemas.model_io import GenerationResult, ModelUsage


def test_adapter_turns_only_validated_structured_decisions_into_tool_calls():
    observed = []

    class Gateway:
        model = "test-model"

        async def generate(self, request, output_type, budget):
            observed.append(request)
            return GenerationResult(
                output=AgentDecision(
                    action="search_policy",
                    query="return inspection",
                    recommendation=None,
                    citation_ids=[],
                ),
                usage=ModelUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                model=self.model,
                prompt_version=request.prompt_version,
                prompt_sha256="a" * 64,
                response_id="test",
                estimated_cost_microusd=1,
            )

    calls = []
    model = BoundedChatModel(Gateway(), RunBudget(AgentConfig()), lambda: calls.append(True))
    result = asyncio.run(
        model.ainvoke(
            [
                SystemMessage(content="Rules"),
                HumanMessage(content="Signals"),
                ToolMessage(
                    content='{"type":"tool_evidence","passages":[]}',
                    tool_call_id="previous",
                    name="search_policy",
                ),
            ],
            config={"callbacks": []},
        )
    )
    assert result.tool_calls[0]["name"] == "search_policy"
    assert result.tool_calls[0]["args"] == {"query": "return inspection"}
    assert calls == [True] and len(model.generations) == 1
    assert observed[0].messages[-1].role == "user"


def test_adapter_refuses_unregistered_execution_tools():
    from types import SimpleNamespace

    from app.harness.gateway import ModelGatewayError

    model = BoundedChatModel(None, RunBudget(AgentConfig()), lambda: None)
    with pytest.raises(ModelGatewayError, match="MODEL_TOOLS_UNSUPPORTED"):
        model.bind_tools([SimpleNamespace(name="execute_refund")])
