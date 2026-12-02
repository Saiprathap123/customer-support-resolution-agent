"""Load financial evidence from one PostgreSQL MVCC statement snapshot."""

import hashlib
import json

from sqlalchemy import and_, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import Session

from app.db.models import (
    Delivery,
    Order,
    OrderItem,
    Payment,
    PolicyChunk,
    PolicyDocument,
    RefundOperation,
    Return,
    Ticket,
)
from app.schemas.eligibility import RefundFacts
from app.services.tickets import TicketNotFound


def digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _object(model, fields: tuple[str, ...]):
    return func.jsonb_build_object(
        *[part for name in fields for part in (name, getattr(model, name))]
    )


def _array(value, *ordering):
    return func.coalesce(
        func.jsonb_agg(aggregate_order_by(value, *ordering)), cast(literal("[]"), JSONB)
    )


def _order_rows(model, fields: tuple[str, ...]):
    return (
        select(_array(_object(model, fields), model.id))
        .where(model.tenant_id == Order.tenant_id, model.order_id == Order.id)
        .correlate(Order)
        .scalar_subquery()
    )


def _policies():
    candidates = (
        select(PolicyDocument.id)
        .where(
            PolicyDocument.tenant_id == Order.tenant_id,
            PolicyDocument.name == "refund",
            PolicyDocument.effective_from <= Order.delivered_at,
            or_(
                PolicyDocument.effective_to.is_(None),
                PolicyDocument.effective_to > Order.delivered_at,
            ),
        )
        .order_by(PolicyDocument.id)
        .limit(2)
        .correlate(Order)
    )
    chunks = (
        select(
            _array(
                _object(PolicyChunk, ("section_reference", "content")),
                PolicyChunk.section_reference,
                PolicyChunk.id,
            )
        )
        .where(
            PolicyChunk.tenant_id == Order.tenant_id, PolicyChunk.document_id == PolicyDocument.id
        )
        .correlate(Order, PolicyDocument)
        .scalar_subquery()
    )
    fields = ("id", "name", "version", "effective_from", "effective_to", "source_uri")
    document = func.jsonb_build_object(
        *[part for name in fields for part in (name, getattr(PolicyDocument, name))],
        "chunks",
        chunks,
    )
    return (
        select(_array(document, PolicyDocument.id))
        .where(
            PolicyDocument.tenant_id == Order.tenant_id,
            PolicyDocument.id.in_(candidates),
        )
        .correlate(Order)
        .scalar_subquery()
    )


def load_refund_facts(db: Session, ticket: Ticket, order: Order) -> RefundFacts:
    # A single statement matters: parent row locks cannot serialize independent child
    # updates. Scalar JSON aggregates all observe the same PostgreSQL statement snapshot.
    statement = (
        select(
            Ticket.tenant_id,
            Ticket.id.label("ticket_id"),
            Ticket.customer_id,
            Ticket.order_id,
            Ticket.category,
            Order.status.label("order_status"),
            Order.paid_amount_minor,
            Order.refunded_amount_minor,
            Order.reserved_amount_minor,
            Order.currency,
            Order.delivered_at,
            _order_rows(OrderItem, ("id", "product_id", "quantity", "paid_amount_minor")).label(
                "items"
            ),
            _order_rows(
                Payment, ("id", "amount_minor", "currency", "status", "provider_reference")
            ).label("payments"),
            _order_rows(Delivery, ("status", "delivered_at")).label("deliveries"),
            _order_rows(
                Return, ("id", "status", "requested_at", "received_at", "inspection_status")
            ).label("returns"),
            _order_rows(RefundOperation, ("id", "status", "amount_minor", "currency")).label(
                "refund_operations"
            ),
            _policies().label("policies"),
        )
        .select_from(Ticket)
        .join(
            Order,
            and_(
                Order.tenant_id == Ticket.tenant_id,
                Order.id == Ticket.order_id,
                Order.customer_id == Ticket.customer_id,
            ),
        )
        .where(
            Ticket.tenant_id == ticket.tenant_id,
            Ticket.id == ticket.id,
            Ticket.order_id == order.id,
            Ticket.customer_id == ticket.customer_id,
        )
    )
    row = db.execute(statement).mappings().one_or_none()
    if row is None:
        raise TicketNotFound()
    data = dict(row)
    deliveries = data.pop("deliveries")
    returns = data.pop("returns")
    delivery = deliveries[0] if deliveries else None
    data["delivery_status"] = delivery["status"] if delivery else None
    data["delivery_at"] = delivery["delivered_at"] if delivery else None
    data["returned"] = returns[0] if returns else None
    for policy in data["policies"]:
        chunks = policy.pop("chunks")
        policy["content_hash"] = digest(
            [[chunk["section_reference"], chunk["content"]] for chunk in chunks]
        )
    return RefundFacts.model_validate(data)
