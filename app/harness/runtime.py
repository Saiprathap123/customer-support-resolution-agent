"""Small read-tool runtime. It grants no financial authority and performs no model I/O."""

from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.access import AccessDenied, OrderNotFound, OrderSummary, read_order
from app.auth.tokens import Identity
from app.observability.context import WorkflowTrace
from app.observability.langfuse import AgentTrace
from app.providers.client import MockProviderClient
from app.schemas.eligibility import EligibilityResult, Evidence
from app.schemas.investigation import InvestigationResult
from app.schemas.policies import PolicySearchRequest, PolicySearchResult
from app.services.assessments import preview_eligibility
from app.services.investigation import CaseChanged, CaseDataError, investigate_ticket
from app.services.policy_retrieval import PolicyDataError, search_policy
from app.services.tickets import TicketNotFound

ToolName = Literal[
    "read_order", "preview_refund_eligibility", "search_policy", "investigate_ticket"
]


class AgentConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    allowed_tools: frozenset[ToolName] = frozenset(
        ("read_order", "preview_refund_eligibility", "search_policy", "investigate_ticket")
    )
    max_steps: int = Field(default=8, strict=True, ge=1, le=30)
    max_model_calls: int = Field(default=3, strict=True, ge=1, le=10)
    max_tokens: int = Field(default=6000, strict=True, ge=1, le=100000)
    max_cost_microusd: int = Field(default=100000, strict=True, ge=0, le=1000000)
    timeout_seconds: float = Field(default=30, gt=0, le=120, allow_inf_nan=False)


class BudgetExceeded(Exception):
    pass


class ToolViolation(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class RunBudget:
    def __init__(self, config: AgentConfig, *, clock: Callable[[], float] = monotonic) -> None:
        self.config, self.clock, self.started = config, clock, clock()
        self.steps = self.model_calls = self.reserved_tokens = self.reserved_cost_microusd = 0
        self.halted_reason: str | None = None
        self.on_change: Callable[[], None] | None = None

    def changed(self) -> None:
        if self.on_change:
            self.on_change()

    def check_time(self) -> None:
        self.remaining_seconds()

    def remaining_seconds(self) -> float:
        if self.halted_reason is not None:
            raise BudgetExceeded(self.halted_reason)
        remaining = self.config.timeout_seconds - (self.clock() - self.started)
        if remaining <= 0:
            raise BudgetExceeded("TIME_BUDGET_EXCEEDED")
        return remaining

    def halt(self, reason: str) -> None:
        self.halted_reason = self.halted_reason or reason

    def step(self) -> None:
        self.check_time()
        if self.steps >= self.config.max_steps:
            raise BudgetExceeded("STEP_BUDGET_EXCEEDED")
        self.steps += 1
        self.changed()

    def reserve_model_call(self, *, max_tokens: int, max_cost_microusd: int) -> None:
        if type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("Token reservation must be a positive integer")
        if type(max_cost_microusd) is not int or max_cost_microusd < 0:
            raise ValueError("Cost reservation must be a nonnegative integer")
        self.check_time()
        if self.model_calls >= self.config.max_model_calls:
            raise BudgetExceeded("MODEL_CALL_BUDGET_EXCEEDED")
        if self.reserved_tokens + max_tokens > self.config.max_tokens:
            raise BudgetExceeded("TOKEN_BUDGET_EXCEEDED")
        if self.reserved_cost_microusd + max_cost_microusd > self.config.max_cost_microusd:
            raise BudgetExceeded("COST_BUDGET_EXCEEDED")
        self.step()
        # Conservative reservation is not refunded if usage is absent or a response is lost.
        self.model_calls += 1
        self.reserved_tokens += max_tokens
        self.reserved_cost_microusd += max_cost_microusd
        self.changed()


class OrderArguments(Evidence):
    order_id: UUID


class TicketArguments(Evidence):
    ticket_id: UUID


class OrderCall(Evidence):
    name: Literal["read_order"]
    arguments: OrderArguments


class EligibilityCall(Evidence):
    name: Literal["preview_refund_eligibility"]
    arguments: TicketArguments


class PolicyArguments(PolicySearchRequest):
    ticket_id: UUID


class PolicyCall(Evidence):
    name: Literal["search_policy"]
    arguments: PolicyArguments


class InvestigationCall(Evidence):
    name: Literal["investigate_ticket"]
    arguments: TicketArguments


ToolCall = Annotated[
    OrderCall | EligibilityCall | PolicyCall | InvestigationCall, Field(discriminator="name")
]
TOOL_CALL_SCHEMA = TypeAdapter(ToolCall)


class AgentHarness:
    def __init__(
        self,
        config: AgentConfig,
        identity: Identity,
        session_factory: Callable[[], Session],
        *,
        provider_factory: Callable[[], MockProviderClient] | None = None,
    ) -> None:
        self.config, self.identity, self.session_factory = config, identity, session_factory
        self.provider_factory = provider_factory
        self.budget = RunBudget(config)
        self.trace: AgentTrace | None = None
        self.trace_factory: Callable[[WorkflowTrace], AgentTrace] | None = None
        self.model_fingerprint: dict = {}

    def run_tool(
        self, raw_call: object
    ) -> OrderSummary | EligibilityResult | PolicySearchResult | InvestigationResult:
        self.budget.step()  # Denied/malformed attempts also consume a step.
        if not isinstance(raw_call, dict):
            raise ToolViolation("INVALID_TOOL_ARGUMENTS")
        name = raw_call.get("name")
        if not isinstance(name, str) or name not in self.config.allowed_tools:
            raise ToolViolation("TOOL_NOT_ALLOWED")
        try:
            call = TOOL_CALL_SCHEMA.validate_python(raw_call)
        except ValidationError:
            raise ToolViolation("INVALID_TOOL_ARGUMENTS") from None
        try:
            # Identity is injected by the server. Each tool opens/closes its own DB phase.
            with self.session_factory() as db:
                if isinstance(call, OrderCall):
                    result = read_order(db, self.identity, call.arguments.order_id)
                elif isinstance(call, EligibilityCall):
                    result = preview_eligibility(
                        db, self.identity, call.arguments.ticket_id, now=datetime.now(UTC)
                    )
                elif isinstance(call, PolicyCall):
                    result = search_policy(
                        db,
                        self.identity,
                        call.arguments.ticket_id,
                        PolicySearchRequest(query=call.arguments.query, limit=call.arguments.limit),
                        now=datetime.now(UTC),
                    )
                else:
                    client = (
                        self.provider_factory()
                        if self.provider_factory
                        else MockProviderClient(
                            timeout_seconds=min(1, self.budget.remaining_seconds())
                        )
                    )
                    with client:
                        result = investigate_ticket(
                            db, self.identity, call.arguments.ticket_id, client
                        )
        except AccessDenied:
            raise ToolViolation("ACCESS_DENIED") from None
        except (OrderNotFound, TicketNotFound):
            raise ToolViolation("RESOURCE_NOT_FOUND") from None
        except PolicyDataError:
            raise ToolViolation("POLICY_DATA_INVALID") from None
        except CaseDataError:
            raise ToolViolation("CASE_DATA_INVALID") from None
        except CaseChanged:
            raise ToolViolation("CASE_CHANGED_RETRY") from None
        except SQLAlchemyError:
            raise ToolViolation("TOOL_UNAVAILABLE") from None
        self.budget.check_time()
        return result
