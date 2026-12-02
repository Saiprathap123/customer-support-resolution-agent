"""Ticket ownership and audit invariants. Callers own transaction boundaries."""

from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.auth.access import AccessContext, AccessDenied, OrderNotFound, resolve_access
from app.auth.tokens import Identity
from app.db.models import AccessRole, AuditEvent, Order, Ticket
from app.schemas.tickets import TicketCreate, TicketPage, TicketQuery, TicketView


class TicketNotFound(Exception):
    pass


def scoped_tickets(access: AccessContext) -> Select[tuple[Ticket]]:
    query = (
        select(Ticket)
        .where(Ticket.tenant_id == access.tenant_id)
        .execution_options(populate_existing=True)
    )
    if access.role == AccessRole.CUSTOMER:
        query = query.where(Ticket.customer_id == access.customer_id)
    return query


def create_ticket(db: Session, identity: Identity, request: TicketCreate) -> TicketView:
    access = resolve_access(db, identity)
    if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
        raise AccessDenied()
    query = select(Order).where(Order.id == request.order_id, Order.tenant_id == access.tenant_id)
    if access.role == AccessRole.CUSTOMER:
        query = query.where(Order.customer_id == access.customer_id)
    order = db.scalar(query)
    if order is None:
        raise OrderNotFound()
    ticket = Ticket(
        tenant_id=access.tenant_id,
        customer_id=order.customer_id,
        order_id=order.id,
        category=request.category,
        summary=request.summary,
    )
    db.add(ticket)
    db.flush()
    db.add(
        AuditEvent(
            tenant_id=access.tenant_id,
            run_id=None,
            actor=f"binding:{access.binding_id}",
            event_type="ticket_created",
            redacted_payload={
                "ticket_id": str(ticket.id),
                "order_id": str(order.id),
                "category": ticket.category.value,
            },
        )
    )
    db.flush()
    return TicketView.model_validate(ticket)


def get_ticket(db: Session, identity: Identity, ticket_id: UUID) -> TicketView:
    access = resolve_access(db, identity)
    ticket = db.scalar(scoped_tickets(access).where(Ticket.id == ticket_id))
    if ticket is None:
        raise TicketNotFound()
    return TicketView.model_validate(ticket)


def list_tickets(db: Session, identity: Identity, request: TicketQuery) -> TicketPage:
    access = resolve_access(db, identity)
    query = scoped_tickets(access)
    for field in ("status", "category", "order_id"):
        value = getattr(request, field)
        if value is not None:
            query = query.where(getattr(Ticket, field) == value)
    rows = db.scalars(
        query.order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .offset(request.offset)
        .limit(request.limit + 1)
    ).all()
    return TicketPage(
        items=[TicketView.model_validate(row) for row in rows[: request.limit]],
        limit=request.limit,
        offset=request.offset,
        has_more=len(rows) > request.limit,
    )
