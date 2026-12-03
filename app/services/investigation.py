"""Scoped read snapshots and one separate shipping observation; never financial authority."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.access import resolve_access
from app.auth.tokens import Identity
from app.providers.client import MockProviderClient
from app.providers.contracts import ErrorCode, ProviderError, Shipment
from app.schemas.investigation import (
    CaseSnapshot,
    InvestigationResult,
    ShipmentFacts,
    ShipmentObservation,
)
from app.services.tickets import TicketNotFound


class CaseDataError(Exception):
    pass


class CaseChanged(Exception):
    pass


SNAPSHOT = text("""
SELECT t.tenant_id, t.id AS ticket_id, t.category, t.status,
    CASE WHEN length(t.summary) <= 4000 THEN t.summary END AS complaint,
    jsonb_build_object('id', o.id, 'status', o.status, 'currency', o.currency,
        'paid_amount_minor', o.paid_amount_minor, 'refunded_amount_minor', o.refunded_amount_minor,
        'reserved_amount_minor', o.reserved_amount_minor,
        'delivered_at', o.delivered_at) AS "order",
    (SELECT coalesce(jsonb_agg(x ORDER BY x.id), '[]') FROM (
        SELECT i.id, i.product_id, i.quantity, i.paid_amount_minor FROM order_items i
        WHERE i.tenant_id = o.tenant_id AND i.order_id = o.id ORDER BY i.id LIMIT 101
    ) x) AS items,
    (SELECT coalesce(jsonb_agg(x ORDER BY x.id), '[]') FROM (
        SELECT p.id, p.status, p.amount_minor, p.currency FROM payments p
        WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id ORDER BY p.id LIMIT 2
    ) x) AS payments,
    (SELECT coalesce(jsonb_agg(x ORDER BY x.id), '[]') FROM (
        SELECT r.id, r.status, r.amount_minor, r.currency FROM refund_operations r
        WHERE r.tenant_id = o.tenant_id AND r.order_id = o.id ORDER BY r.id LIMIT 21
    ) x) AS refund_operations,
    CASE WHEN d.id IS NOT NULL THEN jsonb_build_object('tracking_reference', d.tracking_reference,
        'status', d.status, 'delivered_at', d.delivered_at) END AS recorded_shipment,
    CASE WHEN r.id IS NOT NULL THEN jsonb_build_object('id', r.id, 'status', r.status,
        'requested_at', r.requested_at, 'received_at', r.received_at,
        'inspection_status', r.inspection_status) END AS returned
FROM tickets t JOIN orders o ON o.tenant_id = t.tenant_id AND o.id = t.order_id
    AND o.customer_id = t.customer_id
LEFT JOIN deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
LEFT JOIN returns r ON r.tenant_id = o.tenant_id AND r.order_id = o.id
JOIN access_bindings b ON b.id = :binding_id AND b.tenant_id = t.tenant_id
    AND b.enabled AND b.role = :role
    AND b.customer_id IS NOT DISTINCT FROM CAST(:customer_id AS uuid)
    AND b.issuer = :issuer AND b.subject = :subject
WHERE t.id = :ticket_id AND t.tenant_id = :tenant_id
    AND (b.role != 'customer' OR t.customer_id = b.customer_id)
""")


def read_case_snapshot(
    db: Session, identity: Identity, ticket_id: UUID, *, now: datetime
) -> tuple[UUID, CaseSnapshot]:
    access = resolve_access(db, identity)
    row = (
        db.execute(
            SNAPSHOT,
            dict(
                binding_id=access.binding_id,
                role=access.role.value,
                customer_id=access.customer_id,
                issuer=identity.issuer,
                subject=identity.subject,
                ticket_id=ticket_id,
                tenant_id=access.tenant_id,
            ),
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise TicketNotFound()
    data = dict(row)
    tenant = data.pop("tenant_id")
    try:
        return tenant, CaseSnapshot(**data, read_at=now)
    except ValidationError:
        raise CaseDataError() from None


def _shipping(
    shipment: Shipment | None,
    failure: ProviderError | None,
    tenant: UUID,
    snapshot: CaseSnapshot,
    checked_at: datetime,
) -> ShipmentObservation:
    if failure is not None or shipment is None:
        code = failure.code if failure else ErrorCode.NOT_FOUND
        outcome = (
            "invalid_response"
            if code == ErrorCode.INVALID_RESPONSE
            else "not_found"
            if code == ErrorCode.NOT_FOUND
            else "unavailable"
        )
        return ShipmentObservation(checked_at=checked_at, outcome=outcome, error_code=code)
    try:
        if shipment.tenant_id != tenant or shipment.order_id != snapshot.order.id:
            raise ValueError("Wrong shipment context")
        data = ShipmentFacts.model_validate(
            shipment.model_dump(include={"tracking_reference", "status", "delivered_at"})
        )
        if (data.status == "delivered") != (data.delivered_at is not None) or (
            data.delivered_at is not None and data.delivered_at > checked_at
        ):
            raise ValueError("Invalid delivery time")
    except ValueError:
        return ShipmentObservation(
            checked_at=checked_at, outcome="invalid_response", error_code=ErrorCode.INVALID_RESPONSE
        )
    conflicts = []
    recorded = snapshot.recorded_shipment
    if recorded is not None:
        if data.status != recorded.status:
            conflicts.append("SHIPMENT_STATUS_CONFLICT")
        if data.tracking_reference != recorded.tracking_reference:
            conflicts.append("SHIPMENT_REFERENCE_CONFLICT")
        if data.delivered_at != recorded.delivered_at:
            conflicts.append("SHIPMENT_DELIVERY_TIME_CONFLICT")
    if snapshot.order.delivered_at != data.delivered_at:
        if "SHIPMENT_DELIVERY_TIME_CONFLICT" not in conflicts:
            conflicts.append("SHIPMENT_DELIVERY_TIME_CONFLICT")
    return ShipmentObservation(
        checked_at=checked_at,
        outcome="conflict" if conflicts else "observed",
        data=data,
        conflicts=tuple(conflicts),
    )


def investigate_ticket(
    db: Session,
    identity: Identity,
    ticket_id: UUID,
    provider: MockProviderClient,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> InvestigationResult:
    with db.begin():
        tenant, initial = read_case_snapshot(db, identity, ticket_id, now=clock())
    if db.in_transaction():
        raise RuntimeError("Shipping lookup requires a closed database transaction")
    shipment, failure = None, None
    try:
        shipment = provider.get_shipment(tenant, initial.order.id)
    except ProviderError as exc:
        failure = exc
    checked_at = clock()
    with db.begin():
        current_tenant, current = read_case_snapshot(db, identity, ticket_id, now=clock())
        if (current_tenant, current.order.id) != (tenant, initial.order.id):
            raise CaseChanged()
    return InvestigationResult(
        facts=current, shipping=_shipping(shipment, failure, tenant, current, checked_at)
    )
