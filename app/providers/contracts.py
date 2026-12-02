from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.db.models import DeliveryStatus, TicketStatus

Reference = Annotated[
    str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_:.\-]+$")
]
MinorUnits = Annotated[int, Field(strict=True, gt=0, le=9_223_372_036_854_775_807)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RefundRequest(Contract):
    tenant_id: UUID
    order_id: UUID
    payment_reference: Reference
    idempotency_key: Reference
    amount_minor: MinorUnits
    currency: Literal["INR"] = "INR"


class RefundReceipt(RefundRequest):
    provider_reference: Reference
    currency: Literal["INR"] = Field(...)
    status: Literal["succeeded"]


class PaymentRecord(Contract):
    tenant_id: UUID
    order_id: UUID
    payment_reference: Reference
    captured_amount_minor: Annotated[int, Field(strict=True, ge=0, le=9_223_372_036_854_775_807)]
    currency: Literal["INR"] = "INR"


class Shipment(Contract):
    tenant_id: UUID
    order_id: UUID
    tracking_reference: Reference
    status: DeliveryStatus
    delivered_at: datetime | None = None


class TicketUpdate(Contract):
    tenant_id: UUID
    ticket_id: UUID
    idempotency_key: Reference
    status: TicketStatus
    message: Annotated[str, StringConstraints(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")]


class TicketReceipt(TicketUpdate):
    provider_reference: Reference


class ErrorCode(StrEnum):
    NOT_FOUND = "NOT_FOUND"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    PAYMENT_MISMATCH = "PAYMENT_MISMATCH"
    AMOUNT_EXCEEDED = "AMOUNT_EXCEEDED"
    PROVIDER_REJECTED = "PROVIDER_REJECTED"
    TIMEOUT = "TIMEOUT"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    INVALID_RESPONSE = "INVALID_RESPONSE"


class ProviderFailure(Contract):
    code: ErrorCode
    outcome_unknown: bool = Field(strict=True)


class ProviderError(Exception):
    def __init__(self, code: ErrorCode, *, outcome_unknown: bool = False) -> None:
        self.code = code
        self.outcome_unknown = outcome_unknown
        super().__init__(code.value)
