from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.db.models import SyncStatus, TicketCategory, TicketStatus


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: UUID
    category: TicketCategory
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    @field_validator("summary")
    @classmethod
    def postgres_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Summary must not contain NUL characters")
        return value


class TicketQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)
    status: TicketStatus | None = None
    category: TicketCategory | None = None
    order_id: UUID | None = None


class TicketView(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    order_id: UUID
    category: TicketCategory
    summary: str
    status: TicketStatus
    provider_sync_status: SyncStatus
    created_at: datetime


class TicketPage(BaseModel):
    items: list[TicketView]
    limit: int
    offset: int
    has_more: bool
