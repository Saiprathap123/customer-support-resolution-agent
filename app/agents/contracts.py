from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.db.models import TicketCategory
from app.schemas.eligibility import EligibilityResult, Evidence
from app.schemas.investigation import InvestigationResult
from app.schemas.model_io import ModelUsage
from app.schemas.policies import CitationId, PolicyPassage, PolicySearchRequest

Recommendation = Literal["request_approval", "request_information", "report_shipment", "escalate"]


def policy_queries(category: TicketCategory) -> tuple[str, ...]:
    return {
        "refund": ("captured payment", "return inspection", "refund approval"),
        "order_status": ("shipment",),
        "damaged_item": ("evidence",),
    }[category]


class AgentDecision(Evidence):
    action: Literal["search_policy", "finish"]
    query: Annotated[str, Field(min_length=1, max_length=300)] | None
    recommendation: Recommendation | None
    citation_ids: Annotated[list[CitationId], Field(max_length=5)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.action == "search_policy":
            if self.query is None or self.recommendation is not None or self.citation_ids:
                raise ValueError("Search decisions contain only a query")
            PolicySearchRequest(query=self.query)
        elif self.query is not None or self.recommendation is None:
            raise ValueError("Final decisions require a recommendation and no query")
        return self


class GenerationMetadata(Evidence):
    model: str
    prompt_version: str
    prompt_sha256: str
    usage: ModelUsage
    estimated_cost_microusd: int


class AnalysisBudget(Evidence):
    steps: int
    model_calls: int
    reserved_tokens: int
    reserved_cost_microusd: int


class AnalysisResult(Evidence):
    analysis_id: UUID
    ticket_id: UUID
    workflow_version: Literal["support-analysis-v1"] = "support-analysis-v1"
    financial_authority: Literal[False] = False
    financial_facts_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    langfuse_trace_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    status: Literal["recommendation", "escalated"]
    recommendation: Recommendation
    reason_code: str
    message: str
    investigation: InvestigationResult | None
    eligibility: EligibilityResult | None
    citations: tuple[PolicyPassage, ...]
    generations: tuple[GenerationMetadata, ...]
    budget: AnalysisBudget
