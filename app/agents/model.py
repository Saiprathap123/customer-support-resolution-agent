"""LangChain model adapter over our bounded structured gateway, sharing one budget."""

import asyncio
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from typing import Any
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from app.agents.contracts import AgentDecision, GenerationMetadata
from app.harness.gateway import GroqGateway, ModelGatewayError
from app.harness.runtime import RunBudget
from app.observability.langfuse import AgentTrace
from app.schemas.model_io import GenerationRequest, ModelMessage

PROMPT_VERSION = "support-evidence-agent-v2"


class BoundedChatModel(BaseChatModel):
    _gateway: GroqGateway = PrivateAttr()
    _budget: RunBudget = PrivateAttr()
    _before_call: Callable[[], None] = PrivateAttr()
    _generations: list[GenerationMetadata] = PrivateAttr(default_factory=list)
    _decision: AgentDecision | None = PrivateAttr(default=None)
    _trace: AgentTrace | None = PrivateAttr(default=None)

    def __init__(
        self,
        gateway: GroqGateway,
        budget: RunBudget,
        before_call: Callable[[], None],
        trace: AgentTrace | None = None,
    ):
        super().__init__(cache=False, disable_streaming=True)
        self._gateway, self._budget, self._before_call = gateway, budget, before_call
        self._trace = trace

    @property
    def _llm_type(self) -> str:
        return "bounded-groq-structured"

    @property
    def generations(self) -> tuple[GenerationMetadata, ...]:
        return tuple(self._generations)

    @property
    def decision(self) -> AgentDecision | None:
        return self._decision

    def bind_tools(self, tools: Sequence, *, tool_choice: str | None = None, **kwargs: Any):
        if [getattr(tool, "name", None) for tool in tools] != ["search_policy"]:
            raise ModelGatewayError("MODEL_TOOLS_UNSUPPORTED")
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        raise ModelGatewayError("MODEL_ASYNC_REQUIRED")

    async def _agenerate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any
    ) -> ChatResult:
        await asyncio.to_thread(self._before_call)
        payload = []
        for message in messages:
            if not isinstance(message.content, str):
                raise ModelGatewayError("MODEL_REQUEST_INVALID")
            role = {"system": "system", "ai": "assistant"}.get(message.type, "user")
            payload.append(ModelMessage(role=role, content=message.content))
        with self._trace.span("model.generate", "generation") if self._trace else nullcontext():
            generated = await self._gateway.generate(
                GenerationRequest(
                    prompt_version=PROMPT_VERSION, messages=tuple(payload), max_output_tokens=512
                ),
                AgentDecision,
                self._budget,
            )
            if self._trace:
                self._trace.generation(
                    model=generated.model,
                    prompt_hash=generated.prompt_sha256,
                    input_tokens=generated.usage.prompt_tokens,
                    output_tokens=generated.usage.completion_tokens,
                    cost_microusd=generated.estimated_cost_microusd,
                )
        self._generations.append(
            GenerationMetadata(
                model=generated.model,
                prompt_version=generated.prompt_version,
                prompt_sha256=generated.prompt_sha256,
                usage=generated.usage,
                estimated_cost_microusd=generated.estimated_cost_microusd,
            )
        )
        self._decision = decision = generated.output
        calls = (
            [
                {
                    "name": "search_policy",
                    "args": {"query": decision.query},
                    "id": "call_" + uuid4().hex,
                    "type": "tool_call",
                }
            ]
            if decision.action == "search_policy"
            else []
        )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(content=decision.model_dump_json(), tool_calls=calls)
                )
            ]
        )
