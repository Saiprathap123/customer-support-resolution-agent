from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.access import AccessDenied
from app.db.demo_data import demo_id
from app.db.models import AccessBinding, AuditEvent, DeliveryStatus, RefundOperation, WorkflowRun
from app.providers.contracts import ErrorCode, ProviderError, Shipment
from app.services.investigation import investigate_ticket
from app.services.tickets import TicketNotFound

pytestmark = pytest.mark.postgres


class Provider:
    def __init__(self, db, shipment=None, failure=None, on_call=None):
        self.db, self.shipment, self.failure, self.on_call = db, shipment, failure, on_call
        self.calls = []

    def get_shipment(self, tenant, order):
        assert not self.db.in_transaction(), "Database transaction held during HTTP"
        self.calls.append((tenant, order))
        if self.on_call:
            self.on_call()
        if self.failure:
            raise self.failure
        return self.shipment


@contextmanager
def setup_case(case):
    with Session(case.engine) as db:
        yield db, Provider(db)


def test_owned_investigation_returns_recorded_facts_without_business_writes(
    committed_assessment_case,
):
    case = committed_assessment_case
    with setup_case(case) as (db, provider):
        result = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert result.facts.ticket_id == case.ticket_id
        assert result.facts.order.paid_amount_minor == 249900
        assert result.facts.payments[0].status == "captured"
        assert result.facts.returned.inspection_status == "passed"
        assert result.shipping.outcome == "not_found" and result.shipping.data is None
        assert result.facts.complaint_trust == "untrusted_customer_text"
        assert len(provider.calls) == 1 and not db.in_transaction()
        public = result.model_dump(mode="json")
        assert "email" not in str(public) and "customer_id" not in str(public)
        for model in (AuditEvent, RefundOperation, WorkflowRun):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_inaccessible_case_is_hidden_before_any_provider_call(committed_assessment_case):
    case = committed_assessment_case
    with setup_case(case) as (db, provider):
        for ticket in (demo_id("tickets", "return_in_transit"), uuid4()):
            with pytest.raises(TicketNotFound):
                investigate_ticket(db, case.identity, ticket, provider, clock=lambda: case.now)
        assert not provider.calls


def test_revocation_during_provider_call_suppresses_all_evidence(committed_assessment_case):
    case = committed_assessment_case

    def revoke():
        with Session(case.engine) as writer, writer.begin():
            writer.scalar(
                select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
            ).enabled = False

    with setup_case(case) as (db, provider):
        provider.on_call = revoke
        with pytest.raises(AccessDenied):
            investigate_ticket(db, case.identity, case.ticket_id, provider, clock=lambda: case.now)
        assert len(provider.calls) == 1


@pytest.mark.parametrize(
    "code", [ErrorCode.TIMEOUT, ErrorCode.UNAVAILABLE, ErrorCode.INVALID_RESPONSE]
)
def test_provider_failures_preserve_facts_and_explicit_uncertainty(committed_assessment_case, code):
    case = committed_assessment_case
    with setup_case(case) as (db, provider):
        provider.failure = ProviderError(code)
        result = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert result.facts.order.paid_amount_minor == 249900
        assert result.shipping.error_code == code and result.shipping.data is None
        assert result.shipping.outcome == (
            "invalid_response" if code == ErrorCode.INVALID_RESPONSE else "unavailable"
        )
        assert len(provider.calls) == 1


def test_provider_dates_and_recorded_conflicts_are_not_claimed_as_confirmation(
    committed_assessment_case,
):
    case = committed_assessment_case
    from app.db.demo_data import DEMO_TENANT_ID

    order = demo_id("orders", "eligible_refund")
    with setup_case(case) as (db, provider):
        provider.shipment = Shipment(
            tenant_id=DEMO_TENANT_ID,
            order_id=order,
            tracking_reference="synthetic_tracking_eligible_refund",
            status="in_transit",
        )
        result = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert result.shipping.outcome == "conflict"
        assert "SHIPMENT_STATUS_CONFLICT" in result.shipping.conflicts
        provider.shipment = provider.shipment.model_copy(
            update={
                "status": DeliveryStatus.DELIVERED,
                "delivered_at": case.now + timedelta(days=1),
            }
        )
        invalid = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert invalid.shipping.outcome == "invalid_response" and invalid.shipping.data is None


def test_matching_provider_facts_repeat_and_have_explicit_source(committed_assessment_case):
    from app.services.investigation import read_case_snapshot

    case = committed_assessment_case
    with setup_case(case) as (db, provider):
        with db.begin():
            tenant, facts = read_case_snapshot(db, case.identity, case.ticket_id, now=case.now)
        provider.shipment = Shipment(
            tenant_id=tenant, order_id=facts.order.id, **facts.recorded_shipment.model_dump()
        )
        first = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        second = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert first == second and first.shipping.outcome == "observed"
        assert first.shipping.source == "mock_shipping_provider" and not first.financial_authority


@pytest.mark.parametrize("invalid", ["wrong_tenant", "wrong_order", "naive_time", "missing_time"])
def test_unusable_shipment_receipts_never_become_provider_evidence(
    committed_assessment_case, invalid
):
    from app.services.investigation import read_case_snapshot

    case = committed_assessment_case
    with setup_case(case) as (db, provider):
        with db.begin():
            tenant, facts = read_case_snapshot(db, case.identity, case.ticket_id, now=case.now)
        fields = dict(
            tenant_id=tenant, order_id=facts.order.id, **facts.recorded_shipment.model_dump()
        )
        if invalid == "wrong_tenant":
            fields["tenant_id"] = uuid4()
        elif invalid == "wrong_order":
            fields["order_id"] = uuid4()
        elif invalid == "naive_time":
            fields["delivered_at"] = case.now.replace(tzinfo=None)
        else:
            fields["delivered_at"] = None
        provider.shipment = Shipment(**fields)
        result = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert result.shipping.outcome == "invalid_response" and result.shipping.data is None


def test_item_bound_is_explicit_and_never_silently_drops_records(committed_assessment_case):
    from app.db.demo_data import DEMO_TENANT_ID
    from app.db.models import OrderItem
    from app.services.investigation import CaseDataError

    case = committed_assessment_case
    with Session(case.engine) as writer, writer.begin():
        for _ in range(100):
            writer.add(
                OrderItem(
                    tenant_id=DEMO_TENANT_ID,
                    order_id=demo_id("orders", "eligible_refund"),
                    product_id=demo_id("products", "headphones"),
                    quantity=1,
                    paid_amount_minor=1,
                )
            )
    with setup_case(case) as (db, provider):
        with pytest.raises(CaseDataError):
            investigate_ticket(db, case.identity, case.ticket_id, provider, clock=lambda: case.now)
        assert not provider.calls


def test_case_order_change_during_lookup_requires_retry(committed_assessment_case):
    from app.db.demo_data import DEMO_TENANT_ID
    from app.db.models import Order, Ticket
    from app.services.investigation import CaseChanged

    case = committed_assessment_case

    def change_order():
        with Session(case.engine) as writer, writer.begin():
            order = Order(
                tenant_id=DEMO_TENANT_ID,
                customer_id=demo_id("customers", "1"),
                currency="INR",
                paid_amount_minor=100,
                status="paid",
            )
            writer.add(order)
            writer.flush()
            writer.get(Ticket, case.ticket_id).order_id = order.id

    with setup_case(case) as (db, provider):
        provider.on_call = change_order
        with pytest.raises(CaseChanged):
            investigate_ticket(db, case.identity, case.ticket_id, provider, clock=lambda: case.now)


def test_foreign_tenant_membership_cannot_read_case_or_call_provider(committed_assessment_case):
    from app.db.models import AccessRole

    case = committed_assessment_case
    with Session(case.engine) as writer, writer.begin():
        binding = writer.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        )
        binding.tenant_id, binding.role, binding.customer_id = uuid4(), AccessRole.REVIEWER, None
    with setup_case(case) as (db, provider):
        with pytest.raises(TicketNotFound):
            investigate_ticket(db, case.identity, case.ticket_id, provider, clock=lambda: case.now)
        assert not provider.calls


def test_facts_are_reloaded_after_provider_response(committed_assessment_case):
    from app.db.models import Payment

    case = committed_assessment_case

    def change_payment():
        with Session(case.engine) as writer, writer.begin():
            writer.scalar(
                select(Payment).where(Payment.order_id == demo_id("orders", "eligible_refund"))
            ).status = "pending"

    with setup_case(case) as (db, provider):
        provider.on_call = change_payment
        result = investigate_ticket(
            db, case.identity, case.ticket_id, provider, clock=lambda: case.now
        )
        assert result.facts.payments[0].status == "pending"
