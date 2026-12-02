from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.auth.access import AccessDenied
from app.db.demo_data import demo_id
from app.db.models import (
    AccessRole,
    ActionProposal,
    Approval,
    AuditEvent,
    Order,
    RefundOperation,
    WorkflowRun,
)
from app.schemas.assessments import AssessmentRequest
from app.services.assessments import (
    AssessmentFormatError,
    assess_ticket,
    get_assessment,
    get_proposal,
    preview_eligibility,
)
from app.services.tickets import TicketNotFound

pytestmark = pytest.mark.postgres


def test_preview_refreshes_evidence_after_a_separate_committed_change(committed_assessment_case):
    from sqlalchemy.orm import Session

    from app.db.models import Payment, PaymentStatus

    case = committed_assessment_case
    with Session(case.engine) as reader:
        cached_payment = reader.get(Payment, demo_id("payments", "eligible_refund"))
        assert cached_payment.status == PaymentStatus.CAPTURED
        assert (
            preview_eligibility(reader, case.identity, case.ticket_id, now=case.now).outcome
            == "eligible"
        )
        with Session(case.engine) as writer, writer.begin():
            payment = writer.get(Payment, cached_payment.id)
            payment.status = PaymentStatus.PENDING
        assert (
            preview_eligibility(reader, case.identity, case.ticket_id, now=case.now).reason_code
            == "PAYMENT_NOT_CAPTURED"
        )


def test_concurrent_replay_creates_exactly_one_run_and_proposal(committed_assessment_case):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy.orm import Session

    case = committed_assessment_case
    request = AssessmentRequest(request_id=uuid4())
    barrier = Barrier(2)

    def attempt(_):
        with Session(case.engine) as db, db.begin():
            barrier.wait(timeout=10)
            return assess_ticket(db, case.identity, case.ticket_id, request, now=case.now)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert sum(result.created for result in results) == 1
    assert results[0].view == results[1].view
    with Session(case.engine) as db:
        for model in (WorkflowRun, ActionProposal, AuditEvent):
            assert db.scalar(select(func.count()).select_from(model)) == 1


def test_proposal_never_combines_facts_from_incompatible_commits(committed_assessment_case):
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    from app.db.models import InspectionStatus, Payment, PaymentStatus, Return

    case = committed_assessment_case
    with Session(case.engine) as writer, writer.begin():
        writer.execute(
            update(Payment)
            .where(Payment.id == demo_id("payments", "eligible_refund"))
            .values(status=PaymentStatus.PENDING)
        )
    switched = []

    def change_after_return_read(connection, cursor, statement, parameters, context, executemany):
        if (
            not switched
            and statement.lstrip().lower().startswith("select")
            and "returns" in statement.lower()
        ):
            switched.append(True)
            with Session(case.engine) as writer, writer.begin():
                writer.execute(
                    update(Payment)
                    .where(Payment.id == demo_id("payments", "eligible_refund"))
                    .values(status=PaymentStatus.CAPTURED)
                )
                writer.execute(
                    update(Return)
                    .where(Return.id == demo_id("returns", "eligible_refund"))
                    .values(inspection_status=InspectionStatus.FAILED)
                )

    with Session(case.engine) as reader, reader.begin():
        connection = reader.connection()
        event.listen(connection, "after_cursor_execute", change_after_return_read)
        try:
            result = assess_ticket(
                reader,
                case.identity,
                case.ticket_id,
                AssessmentRequest(request_id=uuid4()),
                now=case.now,
            )
        finally:
            event.remove(connection, "after_cursor_execute", change_after_return_read)
        assert switched
        assert result.view.result.outcome != "eligible" and result.view.proposal is None


def test_persisted_assessment_is_replayable_and_contains_no_approval_or_money_effect(
    db, assessment_case
):
    case = assessment_case
    request = AssessmentRequest(request_id=uuid4())
    first = assess_ticket(db, case.identity, case.ticket_id, request, now=case.now)
    replay = assess_ticket(db, case.identity, case.ticket_id, request, now=case.now)
    assert first.created and not replay.created
    assert first.view == replay.view
    assert first.view.status == "awaiting_approval"
    assert first.view.proposal.amount_minor == 249900
    assert get_assessment(db, case.identity, first.view.id) == first.view
    assert get_proposal(db, case.identity, first.view.proposal.id) == first.view.proposal
    for model, expected in (
        (WorkflowRun, 1),
        (ActionProposal, 1),
        (AuditEvent, 1),
        (Approval, 0),
        (RefundOperation, 0),
    ):
        assert db.scalar(select(func.count()).select_from(model)) == expected
    order = db.get(Order, case.order_id)
    assert order.refunded_amount_minor == order.reserved_amount_minor == 0


def test_replay_stays_historical_but_new_request_and_preview_use_current_facts(db, assessment_case):
    case = assessment_case
    request = AssessmentRequest(request_id=uuid4())
    first = assess_ticket(db, case.identity, case.ticket_id, request, now=case.now)
    db.get(Order, case.order_id).reserved_amount_minor = 1
    db.flush()
    assert (
        assess_ticket(db, case.identity, case.ticket_id, request, now=case.now).view == first.view
    )
    assert (
        preview_eligibility(db, case.identity, case.ticket_id, now=case.now).reason_code
        == "REFUND_IN_PROGRESS"
    )
    second = assess_ticket(
        db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
    )
    assert second.view.proposal is None and second.view.status == "escalated"


@pytest.mark.parametrize(
    "slug,reason",
    [
        ("return_in_transit", "RETURN_NOT_RECEIVED"),
        ("inspection_failed", "INSPECTION_FAILED"),
        ("late_return", "RETURN_WINDOW_EXPIRED"),
        ("above_cap", "EXECUTION_CAP_EXCEEDED"),
        ("payment_pending", "PAYMENT_NOT_CAPTURED"),
        ("order_in_transit", "NOT_A_REFUND_CASE"),
        ("damaged_missing_evidence", "DAMAGED_ITEM_REQUIRES_REVIEW"),
    ],
)
def test_synthetic_scenarios_never_create_unearned_proposals(db, assessment_case, slug, reason):
    case = assessment_case
    case.binding.role, case.binding.customer_id = AccessRole.SUPPORT, None
    db.flush()
    result = assess_ticket(
        db,
        case.identity,
        demo_id("tickets", slug),
        AssessmentRequest(request_id=uuid4()),
        now=case.now,
    )
    assert result.view.result.reason_code == reason and result.view.proposal is None
    if slug == "above_cap":
        assert result.view.result.financial_eligible is True


def test_ownership_and_reviewer_write_boundary(db, assessment_case):
    case = assessment_case
    with pytest.raises(TicketNotFound):
        assess_ticket(
            db,
            case.identity,
            demo_id("tickets", "return_in_transit"),
            AssessmentRequest(request_id=uuid4()),
            now=case.now,
        )
    case.binding.role, case.binding.customer_id = AccessRole.REVIEWER, None
    db.flush()
    assert (
        preview_eligibility(db, case.identity, case.ticket_id, now=case.now).outcome == "eligible"
    )
    with pytest.raises(AccessDenied):
        assess_ticket(
            db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
        )


def test_audit_failure_rolls_back_run_and_proposal(db, assessment_case):
    case = assessment_case

    def break_audit(session, flush_context, instances):
        for row in session.new:
            if isinstance(row, AuditEvent):
                row.actor = None

    event.listen(db, "before_flush", break_audit)
    try:
        with pytest.raises(IntegrityError), db.begin_nested():
            assess_ticket(
                db,
                case.identity,
                case.ticket_id,
                AssessmentRequest(request_id=uuid4()),
                now=case.now,
            )
    finally:
        event.remove(db, "before_flush", break_audit)
    assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 0
    assert db.scalar(select(func.count()).select_from(ActionProposal)) == 0


def test_legacy_workflow_is_not_interpreted_as_a_financial_assessment(db, assessment_case):
    case = assessment_case
    run = WorkflowRun(tenant_id=case.tenant_id, ticket_id=case.ticket_id, order_id=case.order_id)
    db.add(run)
    db.flush()
    with pytest.raises(AssessmentFormatError):
        get_assessment(db, case.identity, run.id)


def test_proposal_snapshot_is_private_and_bound_to_stored_hashes(db, assessment_case):
    from app.services.refund_facts import digest

    case = assessment_case
    result = assess_ticket(
        db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
    )
    row = db.get(ActionProposal, result.view.proposal.id)
    assert digest(row.payload) == row.payload_hash
    assert digest(row.payload["evidence"]) == result.view.proposal.evidence_hash
    assert row.payload["amount_minor"] == row.amount_minor
    assert "customer1@example.test" not in str(row.payload)
    assert "I returned my headphones" not in str(row.payload)
    with pytest.raises(DBAPIError) as error, db.begin_nested():
        row.amount_minor = 1
        db.flush()
    assert "immutable" in str(error.value).lower() or "protected" in str(error.value).lower()


def test_routine_ticket_progress_does_not_change_financial_evidence_hash(db, assessment_case):
    from app.db.models import Ticket, TicketStatus
    from app.services.refund_facts import digest, load_refund_facts

    case = assessment_case
    ticket, order = db.get(Ticket, case.ticket_id), db.get(Order, case.order_id)
    original = digest(load_refund_facts(db, ticket, order).model_dump(mode="json"))
    ticket.status = TicketStatus.AWAITING_APPROVAL
    db.flush()
    assert digest(load_refund_facts(db, ticket, order).model_dump(mode="json")) == original
