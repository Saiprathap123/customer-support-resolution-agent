from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Order, RefundOperation
from app.providers.contracts import RefundReceipt
from app.schemas.approvals import ApprovalRequest, ReviewerDecision
from app.schemas.assessments import AssessmentRequest
from app.schemas.refunds import RefundCommand
from app.services.approvals import decide_approval, request_approval
from app.services.assessments import assess_ticket
from app.services.refunds import prepare_refund, settle_refund

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("different_proposals", [False, True])
def test_parallel_reservation_cannot_double_spend_one_order(refund_case, different_proposals):
    case = refund_case
    proposals = [case.proposal, case.proposal]
    if different_proposals:
        with Session(case.engine) as db, db.begin():
            proposals[1] = assess_ticket(
                db,
                case.identity,
                case.ticket_id,
                AssessmentRequest(request_id=uuid4()),
                now=case.now,
            ).view.proposal
            approval = request_approval(
                db,
                case.identity,
                proposals[1].id,
                ApprovalRequest(expected_payload_hash=proposals[1].payload_hash),
                now=case.now,
            ).approval
            decide_approval(
                db,
                case.reviewer,
                approval.id,
                ReviewerDecision(
                    expected_payload_hash=proposals[1].payload_hash,
                    decision="approved",
                ),
                now=case.now,
            )
    barrier = Barrier(2)

    def reserve(proposal):
        barrier.wait(timeout=5)
        with Session(case.engine) as db, db.begin():
            return prepare_refund(
                db,
                case.identity,
                proposal.id,
                RefundCommand(expected_payload_hash=proposal.payload_hash),
                now=case.now,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, proposals))
    assert sum(result.created for result in results) == 1
    if different_proposals:
        assert sum(result.error == "PROPOSAL_STALE" for result in results) == 1
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 1


def test_concurrent_receipts_apply_success_accounting_once(refund_case):
    case = refund_case
    with Session(case.engine) as db, db.begin():
        plan = prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            now=case.now,
        )
    receipt = RefundReceipt(
        **plan.request.model_dump(), provider_reference="parallel-success", status="succeeded"
    )
    barrier = Barrier(2)

    def finish(_):
        barrier.wait(timeout=5)
        with Session(case.engine) as db, db.begin():
            return settle_refund(db, plan.operation.id, plan.request, plan.actor, receipt=receipt)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(finish, [0, 1]))
    assert all(result.status.value == "succeeded" for result in results)
    with Session(case.engine) as db:
        order = db.get(Order, case.proposal.order_id)
        assert order.refunded_amount_minor == 249900 and order.reserved_amount_minor == 0
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.event_type == "refund_succeeded")
            )
            == 1
        )
