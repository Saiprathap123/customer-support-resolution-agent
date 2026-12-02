from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.db.models import RefundStatus
from app.schemas.assessments import Digest
from app.schemas.eligibility import Evidence, Money, Timestamp


class RefundCommand(Evidence):
    expected_payload_hash: Digest


class RefundView(Evidence):
    id: UUID
    proposal_id: UUID
    run_id: UUID
    ticket_id: UUID
    order_id: UUID
    amount_minor: Money
    currency: Literal["INR"]
    idempotency_key: str
    status: RefundStatus
    dispatch_attempts: Annotated[int, Field(strict=True, ge=0, le=3)]
    provider_reference: str | None
    error_code: str | None
    created_at: Timestamp
