"""Database-established authority. Every service call resolves current membership."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.models import AccessBinding, AccessRole, Order, OrderStatus


class AccessDenied(Exception):
    pass


class OrderNotFound(Exception):
    pass


class AccessContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    binding_id: UUID
    tenant_id: UUID
    role: AccessRole
    customer_id: UUID | None


class OrderSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    status: OrderStatus
    currency: str
    paid_amount_minor: int
    delivered_at: datetime | None


def resolve_access(db: Session, identity: Identity) -> AccessContext:
    # Select scalar values so a reused ORM identity map cannot retain revoked authority.
    row = db.execute(
        select(
            AccessBinding.id,
            AccessBinding.tenant_id,
            AccessBinding.role,
            AccessBinding.customer_id,
        ).where(
            AccessBinding.issuer == identity.issuer,
            AccessBinding.subject == identity.subject,
            AccessBinding.enabled.is_(True),
        )
    ).one_or_none()
    if row is None:
        raise AccessDenied()
    return AccessContext(
        binding_id=row.id, tenant_id=row.tenant_id, role=row.role, customer_id=row.customer_id
    )


def require_reviewer(db: Session, identity: Identity) -> AccessContext:
    access = resolve_access(db, identity)
    if access.role != AccessRole.REVIEWER:
        raise AccessDenied()
    return access


def read_order(db: Session, identity: Identity, order_id: UUID) -> OrderSummary:
    access = resolve_access(db, identity)
    query = select(Order).where(Order.id == order_id, Order.tenant_id == access.tenant_id)
    if access.role == AccessRole.CUSTOMER:
        query = query.where(Order.customer_id == access.customer_id)
    order = db.scalar(query)
    if order is None:
        raise OrderNotFound()
    return OrderSummary.model_validate(order)
