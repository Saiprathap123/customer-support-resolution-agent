"""Load tenant-scoped business evidence; no policy-text interpretation or provider calls."""

import hashlib
import json

from sqlalchemy import or_, select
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
from app.schemas.eligibility import (
    ItemEvidence,
    PaymentEvidence,
    PolicyEvidence,
    RefundEvidence,
    RefundFacts,
    ReturnEvidence,
)


def digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def load_refund_facts(db: Session, ticket: Ticket, order: Order) -> RefundFacts:
    tenant, order_id = ticket.tenant_id, order.id

    def ordered(model):
        return db.scalars(
            select(model)
            .where(model.tenant_id == tenant, model.order_id == order_id)
            .order_by(model.id)
            .execution_options(populate_existing=True)
        ).all()

    deliveries = ordered(Delivery)
    delivery = deliveries[0] if deliveries else None
    returns = ordered(Return)
    returned = returns[0] if returns else None
    policies = []
    if order.delivered_at is not None:
        rows = db.scalars(
            select(PolicyDocument)
            .where(
                PolicyDocument.tenant_id == tenant,
                PolicyDocument.name == "refund",
                PolicyDocument.effective_from <= order.delivered_at,
                or_(
                    PolicyDocument.effective_to.is_(None),
                    PolicyDocument.effective_to > order.delivered_at,
                ),
            )
            .order_by(PolicyDocument.id)
            .limit(2)  # Two candidates already prove ambiguity; never choose one arbitrarily.
            .execution_options(populate_existing=True)
        ).all()
        for policy in rows:
            chunks = db.execute(
                select(PolicyChunk.section_reference, PolicyChunk.content)
                .where(
                    PolicyChunk.tenant_id == tenant,
                    PolicyChunk.document_id == policy.id,
                )
                .order_by(PolicyChunk.section_reference, PolicyChunk.id)
            ).all()
            policies.append(
                PolicyEvidence(
                    id=policy.id,
                    name=policy.name,
                    version=policy.version,
                    effective_from=policy.effective_from,
                    effective_to=policy.effective_to,
                    source_uri=policy.source_uri,
                    content_hash=digest([list(chunk) for chunk in chunks]),
                )
            )
    return RefundFacts(
        tenant_id=tenant,
        ticket_id=ticket.id,
        customer_id=ticket.customer_id,
        order_id=order_id,
        category=ticket.category,
        order_status=order.status,
        paid_amount_minor=order.paid_amount_minor,
        refunded_amount_minor=order.refunded_amount_minor,
        reserved_amount_minor=order.reserved_amount_minor,
        currency=order.currency,
        delivered_at=order.delivered_at,
        delivery_status=delivery.status if delivery else None,
        delivery_at=delivery.delivered_at if delivery else None,
        items=tuple(ItemEvidence.model_validate(row) for row in ordered(OrderItem)),
        payments=tuple(PaymentEvidence.model_validate(row) for row in ordered(Payment)),
        returned=ReturnEvidence.model_validate(returned) if returned else None,
        policies=tuple(policies),
        refund_operations=tuple(
            RefundEvidence.model_validate(row) for row in ordered(RefundOperation)
        ),
    )
