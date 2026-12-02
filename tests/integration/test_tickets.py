from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError

from app.auth.access import AccessDenied, OrderNotFound
from app.auth.tokens import Identity
from app.db.models import AccessBinding, AccessRole, AuditEvent, Ticket, TicketStatus
from app.schemas.tickets import TicketCreate, TicketQuery
from app.services.tickets import TicketNotFound, create_ticket, get_ticket, list_tickets

pytestmark = pytest.mark.postgres
ISSUER = "https://test.us.auth0.com/"


@pytest.fixture
def caller(db, case):
    binding = AccessBinding(
        issuer=ISSUER,
        subject="customer",
        tenant_id=case.tenant_id,
        role=AccessRole.CUSTOMER,
        customer_id=case.customer.id,
    )
    db.add(binding)
    db.flush()
    return Identity(issuer=ISSUER, subject="customer"), binding


def request(case, summary="Returned headphones"):
    return TicketCreate(order_id=case.order.id, category="refund", summary=summary)


def test_creation_uses_owned_order_defaults_and_redacted_audit(db, case, caller):
    identity, binding = caller
    result = create_ticket(db, identity, request(case))
    stored = db.get(Ticket, result.id)
    assert stored.tenant_id == case.tenant_id
    assert stored.customer_id == case.customer.id
    assert result.status == "open"
    assert result.provider_sync_status == "pending"
    audit = db.scalars(select(AuditEvent)).one()
    assert audit.event_type == "ticket_created"
    assert audit.actor == f"binding:{binding.id}"
    assert audit.run_id is None
    assert audit.redacted_payload == {
        "ticket_id": str(result.id),
        "order_id": str(case.order.id),
        "category": "refund",
    }
    assert "headphones" not in str(audit.redacted_payload)


def test_customer_cannot_create_read_or_list_another_customers_ticket(db, case, caller):
    identity, binding = caller
    binding.customer_id = case.other_customer.id
    db.flush()
    with pytest.raises(OrderNotFound):
        create_ticket(db, identity, request(case))
    for ticket_id in (case.ticket.id, uuid4()):
        with pytest.raises(TicketNotFound):
            get_ticket(db, identity, ticket_id)
    assert list_tickets(db, identity, TicketQuery()).items == []
    assert not db.scalars(select(AuditEvent)).all()


@pytest.mark.parametrize("role", [AccessRole.SUPPORT, AccessRole.REVIEWER])
def test_staff_reads_are_tenant_scoped(db, case, caller, role):
    identity, binding = caller
    binding.role, binding.customer_id = role, None
    db.flush()
    assert get_ticket(db, identity, case.ticket.id).id == case.ticket.id
    if role == AccessRole.SUPPORT:
        assert create_ticket(db, identity, request(case)).order_id == case.order.id
    else:
        with pytest.raises(AccessDenied):
            create_ticket(db, identity, request(case))
    binding.tenant_id = uuid4()
    db.flush()
    with pytest.raises(TicketNotFound):
        get_ticket(db, identity, case.ticket.id)
    assert list_tickets(db, identity, TicketQuery(order_id=case.order.id)).items == []
    with pytest.raises((OrderNotFound, AccessDenied)):
        create_ticket(db, identity, request(case))


def test_list_has_stable_order_limits_and_narrowing_filters(db, case, caller):
    identity, _ = caller
    for index in range(3):
        create_ticket(db, identity, request(case, f"Issue {index}"))
    all_items = list_tickets(db, identity, TicketQuery(limit=100)).items
    first = list_tickets(db, identity, TicketQuery(limit=2))
    second = list_tickets(db, identity, TicketQuery(limit=2, offset=2))
    assert first.has_more and not second.has_more
    assert first.items + second.items == all_items
    assert list_tickets(db, identity, TicketQuery(status=TicketStatus.RESOLVED)).items == []
    assert list_tickets(db, identity, TicketQuery(category="order_status")).items == []
    assert list_tickets(db, identity, TicketQuery(order_id=uuid4())).items == []


def test_disabled_and_unmapped_identities_cannot_read_or_write(db, case, caller):
    identity, binding = caller
    binding.enabled = False
    db.flush()
    for who in (identity, Identity(issuer=ISSUER, subject="unknown")):
        with pytest.raises(AccessDenied):
            create_ticket(db, who, request(case))
        with pytest.raises(AccessDenied):
            get_ticket(db, who, case.ticket.id)
        with pytest.raises(AccessDenied):
            list_tickets(db, who, TicketQuery())


def test_audit_failure_rolls_back_ticket(db, case, caller):
    before = db.scalar(select(func.count()).select_from(Ticket))

    def break_audit(session, flush_context, instances):
        for row in session.new:
            if isinstance(row, AuditEvent):
                row.actor = None

    event.listen(db, "before_flush", break_audit)
    try:
        with pytest.raises(IntegrityError), db.begin_nested():
            create_ticket(db, caller[0], request(case))
    finally:
        event.remove(db, "before_flush", break_audit)
    assert db.scalar(select(func.count()).select_from(Ticket)) == before
    assert not db.scalars(select(AuditEvent)).all()
