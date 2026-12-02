from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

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

    @field_validator("idempotency_key")
    @classmethod
    def reconcilable_key(cls, value: str) -> str:
        if value in (".", ".."):
            raise ValueError("Refund key must not be a dot-only URL path segment")
        return value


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
    INVALID_REQUEST = "INVALID_REQUEST"
    NOT_FOUND = "NOT_FOUND"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    PAYMENT_MISMATCH = "PAYMENT_MISMATCH"
    AMOUNT_EXCEEDED = "AMOUNT_EXCEEDED"
    PROVIDER_REJECTED = "PROVIDER_REJECTED"
    TIMEOUT = "TIMEOUT"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    INVALID_RESPONSE = "INVALID_RESPONSE"


ERROR_HTTP_STATUSES = {
    ErrorCode.INVALID_REQUEST: 422,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.IDEMPOTENCY_CONFLICT: 409,
    ErrorCode.PAYMENT_MISMATCH: 422,
    ErrorCode.AMOUNT_EXCEEDED: 422,
    ErrorCode.PROVIDER_REJECTED: 502,
    ErrorCode.TIMEOUT: 504,
    ErrorCode.OUTCOME_UNKNOWN: 504,
    ErrorCode.UNAVAILABLE: 503,
}


class ProviderFailure(Contract):
    code: ErrorCode
    outcome_unknown: bool = Field(strict=True)


class ProviderError(Exception):
    def __init__(self, code: ErrorCode, *, outcome_unknown: bool = False) -> None:
        self.code = code
        self.outcome_unknown = outcome_unknown
        super().__init__(code.value)
