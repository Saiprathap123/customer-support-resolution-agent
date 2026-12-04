from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.agents.contracts import AnalysisBudget, GenerationMetadata
from app.schemas.assessments import AssessmentView, Digest
from app.schemas.eligibility import Evidence, Timestamp
from app.schemas.policies import PolicyPassage


class AgentProposalEvidence(Evidence):
    schema_version: Literal[1] = 1
    request_id: UUID
    ticket_id: UUID
    initiating_binding_id: UUID
    analysis_id: UUID
    langfuse_trace_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    workflow_version: Literal["support-analysis-v1"]
    validated_at: Timestamp
    financial_facts_hash: Digest
    case_facts_hash: Digest
    citations: Annotated[tuple[PolicyPassage, ...], Field(min_length=3, max_length=3)]
    generations: Annotated[tuple[GenerationMetadata, ...], Field(max_length=4)]
    budget: AnalysisBudget


class AgentProposalView(Evidence):
    request_id: UUID
    reason_code: str
    assessment: AssessmentView | None
    evidence: AgentProposalEvidence | None
