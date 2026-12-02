from datetime import UTC
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from app.db.models import (
    DeliveryStatus,
    InspectionStatus,
    OrderStatus,
    PaymentStatus,
    RefundStatus,
    ReturnStatus,
    TicketCategory,
    TicketStatus,
)

Timestamp = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]
Money = Annotated[int, Field(strict=True, ge=0, le=9_223_372_036_854_775_807)]


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", from_attributes=True)


class ItemEvidence(Evidence):
    id: UUID
    product_id: UUID
    quantity: Annotated[int, Field(strict=True, ge=0)]
    paid_amount_minor: Money


class PaymentEvidence(Evidence):
    id: UUID
    amount_minor: Money
    currency: str
    status: PaymentStatus
    provider_reference: str


class ReturnEvidence(Evidence):
    id: UUID
    status: ReturnStatus
    requested_at: Timestamp
    received_at: Timestamp | None
    inspection_status: InspectionStatus


class PolicyEvidence(Evidence):
    id: UUID
    name: str
    version: str
    effective_from: Timestamp
    effective_to: Timestamp | None
    content_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    source_uri: str


class RefundEvidence(Evidence):
    id: UUID
    status: RefundStatus
    amount_minor: Money
    currency: str


class RefundFacts(Evidence):
    tenant_id: UUID
    ticket_id: UUID
    customer_id: UUID
    order_id: UUID
    category: TicketCategory
    ticket_status: TicketStatus
    order_status: OrderStatus
    paid_amount_minor: Money
    refunded_amount_minor: Money
    reserved_amount_minor: Money
    currency: str
    delivered_at: Timestamp | None
    delivery_status: DeliveryStatus | None
    delivery_at: Timestamp | None
    items: tuple[ItemEvidence, ...]
    payments: tuple[PaymentEvidence, ...]
    returned: ReturnEvidence | None
    policies: tuple[PolicyEvidence, ...]
    refund_operations: tuple[RefundEvidence, ...]


class Outcome(StrEnum):
    ELIGIBLE = "eligible"
    INELIGIBLE = "ineligible"
    AWAITING_INFORMATION = "awaiting_information"
    ESCALATED = "escalated"
    NOT_APPLICABLE = "not_applicable"


class Reason(StrEnum):
    ELIGIBLE = "ELIGIBLE_REQUIRES_APPROVAL"
    NOT_REFUND = "NOT_A_REFUND_CASE"
    DAMAGE = "DAMAGED_ITEM_REQUIRES_REVIEW"
    DELIVERY = "DELIVERY_UNCONFIRMED"
    INCONSISTENT = "INCONSISTENT_EVIDENCE"
    POLICY_MISSING = "POLICY_UNAVAILABLE"
    POLICY_AMBIGUOUS = "POLICY_AMBIGUOUS"
    POLICY_UNSUPPORTED = "POLICY_UNSUPPORTED"
    PAYMENT_MISSING = "PAYMENT_MISSING"
    PAYMENT_NOT_CAPTURED = "PAYMENT_NOT_CAPTURED"
    PAYMENT_MISMATCH = "PAYMENT_MISMATCH"
    ITEM_INVALID = "ITEM_EVIDENCE_INVALID"
    RETURN_MISSING = "RETURN_MISSING"
    RETURN_LATE = "RETURN_WINDOW_EXPIRED"
    RETURN_NOT_RECEIVED = "RETURN_NOT_RECEIVED"
    INSPECTION_PENDING = "INSPECTION_PENDING"
    INSPECTION_FAILED = "INSPECTION_FAILED"
    REFUNDED = "REFUND_ALREADY_RECORDED"
    RESERVED = "REFUND_IN_PROGRESS"
    CAP_EXCEEDED = "EXECUTION_CAP_EXCEEDED"


class EligibilityResult(Evidence):
    outcome: Outcome
    reason_code: Reason
    financial_eligible: Annotated[bool, Field(strict=True)] | None = None
    amount_minor: Money | None = None
    currency: str | None = None
    policy_document_id: UUID | None = None
    policy_version: str | None = None
