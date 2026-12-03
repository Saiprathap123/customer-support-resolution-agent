from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.db.models import ProposalStatus, RunStatus
from app.schemas.eligibility import EligibilityResult, Evidence, Money, RefundFacts, Timestamp

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AssessmentRequest(Evidence):
    request_id: UUID


class AssessmentOutput(Evidence):
    schema_version: Literal[1]
    eligibility: EligibilityResult


class ProposalPayload(Evidence):
    schema_version: Literal[1]
    action_type: Literal["refund"]
    tenant_id: UUID
    customer_id: UUID
    order_id: UUID
    amount_minor: Annotated[int, Field(strict=True, gt=0)]
    currency: Literal["INR"]
    policy_document_id: UUID
    policy_version: Literal["v1"]
    ruleset: Literal["synthetic-refund-v1"]
    assessed_at: Timestamp
    evidence: RefundFacts
    evidence_hash: Digest


class ProposalView(Evidence):
    id: UUID
    run_id: UUID
    order_id: UUID
    amount_minor: Money
    currency: Literal["INR"]
    policy_document_id: UUID
    policy_version: Literal["v1"]
    payload_hash: Digest
    evidence_hash: Digest
    status: ProposalStatus
    created_at: Timestamp


class AssessmentView(Evidence):
    id: UUID
    ticket_id: UUID
    order_id: UUID
    status: RunStatus
    assessed_at: Timestamp
    result: EligibilityResult
    proposal: ProposalView | None
    langfuse_trace_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
