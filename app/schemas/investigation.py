from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.db.models import DeliveryStatus, OrderStatus, PaymentStatus, TicketCategory, TicketStatus
from app.providers.contracts import ErrorCode, Reference
from app.schemas.eligibility import (
    Evidence,
    ItemEvidence,
    Money,
    RefundEvidence,
    ReturnEvidence,
    Timestamp,
)


class RecordedOrder(Evidence):
    id: UUID
    status: OrderStatus
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    paid_amount_minor: Money
    refunded_amount_minor: Money
    reserved_amount_minor: Money
    delivered_at: Timestamp | None


class RecordedPayment(Evidence):
    id: UUID
    amount_minor: Money
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    status: PaymentStatus


class ShipmentFacts(Evidence):
    tracking_reference: Reference
    status: DeliveryStatus
    delivered_at: Timestamp | None


class CaseSnapshot(Evidence):
    ticket_id: UUID
    category: TicketCategory
    status: TicketStatus
    complaint: Annotated[str, Field(min_length=1, max_length=4000)]
    complaint_trust: Literal["untrusted_customer_text"] = "untrusted_customer_text"
    source: Literal["application_database"] = "application_database"
    read_at: Timestamp
    order: RecordedOrder
    items: Annotated[tuple[ItemEvidence, ...], Field(max_length=100)]
    payments: Annotated[tuple[RecordedPayment, ...], Field(max_length=1)]
    returned: ReturnEvidence | None
    refund_operations: Annotated[tuple[RefundEvidence, ...], Field(max_length=20)]
    recorded_shipment: ShipmentFacts | None


class ShipmentObservation(Evidence):
    source: Literal["mock_shipping_provider"] = "mock_shipping_provider"
    checked_at: Timestamp
    outcome: Literal["observed", "not_found", "unavailable", "invalid_response", "conflict"]
    data: ShipmentFacts | None = None
    error_code: ErrorCode | None = None
    conflicts: tuple[
        Literal[
            "SHIPMENT_STATUS_CONFLICT",
            "SHIPMENT_REFERENCE_CONFLICT",
            "SHIPMENT_DELIVERY_TIME_CONFLICT",
        ],
        ...,
    ] = ()


class InvestigationResult(Evidence):
    evidence_version: Literal["case-investigation-v1"] = "case-investigation-v1"
    financial_authority: Literal[False] = False
    facts: CaseSnapshot
    shipping: ShipmentObservation
