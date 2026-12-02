from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.db.models import ApprovalDecision
from app.schemas.assessments import Digest
from app.schemas.eligibility import Evidence, Money, Timestamp


class ApprovalRequest(Evidence):
    expected_payload_hash: Digest


class ReviewerDecision(ApprovalRequest):
    decision: Literal["approved", "rejected"]


class ApprovalQuery(Evidence):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)
    decision: ApprovalDecision | None = ApprovalDecision.PENDING
    active_only: bool = True


class ApprovalState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    PROCESSING = "processing"
    REJECTED = "rejected"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"
    EXECUTED = "executed"


class ApprovalCode(StrEnum):
    VALID = "APPROVAL_VALID"
    IN_USE = "APPROVAL_IN_USE"
    PENDING = "APPROVAL_PENDING"
    REJECTED = "APPROVAL_REJECTED"
    EXPIRED = "APPROVAL_EXPIRED"
    STALE = "PROPOSAL_STALE"
    NOT_PENDING = "PROPOSAL_NOT_PENDING"
    HASH_MISMATCH = "PROPOSAL_HASH_MISMATCH"
    RECORDED = "DECISION_ALREADY_RECORDED"
    REVOKED = "REVIEWER_AUTHORITY_REVOKED"
    EXECUTED = "PROPOSAL_ALREADY_EXECUTED"
    FORMAT = "APPROVAL_FORMAT_UNSUPPORTED"


class ApprovalCheck(Evidence):
    valid: Annotated[bool, Field(strict=True)]
    reason_code: ApprovalCode


class ApprovalView(Evidence):
    id: UUID
    proposal_id: UUID
    run_id: UUID
    ticket_id: UUID
    order_id: UUID
    amount_minor: Money
    currency: Literal["INR"]
    payload_hash: Digest
    evidence_hash: Digest
    decision: ApprovalDecision
    state: ApprovalState
    requested_at: Timestamp
    expires_at: Timestamp
    reviewer_binding_id: UUID | None
    decided_at: Timestamp | None


class ApprovalPage(Evidence):
    items: list[ApprovalView]
    limit: int
    offset: int
    has_more: bool
