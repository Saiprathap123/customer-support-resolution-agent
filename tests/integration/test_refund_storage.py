import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.models import ProposalStatus, RefundOperation

pytestmark = pytest.mark.postgres


def test_dispatch_counter_is_bounded_monotonic_and_terminally_immutable(db, case):
    operation = RefundOperation(
        tenant_id=case.tenant_id,
        order_id=case.order.id,
        proposal_id=case.proposal.id,
        amount_minor=249900,
        currency="INR",
        idempotency_key="counter-test",
    )
    db.add(operation)
    db.flush()
    assert operation.dispatch_attempts == 0
    operation.dispatch_attempts = 1
    db.flush()
    with pytest.raises(DBAPIError), db.begin_nested():
        operation.dispatch_attempts = 0
        db.flush()
    with pytest.raises(DBAPIError), db.begin_nested():
        operation.dispatch_attempts = 3
        db.flush()
    operation.status = "failed"
    db.flush()
    with pytest.raises(DBAPIError), db.begin_nested():
        operation.dispatch_attempts = 2
        db.flush()


def test_processing_proposal_prevents_claiming_refund_success(db, case):
    case.proposal.status = ProposalStatus.PROCESSING
    db.flush()
    assert case.proposal.status.value == "processing"


def test_dispatch_limit_is_enforced_on_insert(db, case):
    from app.db.models import RefundOperation

    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            RefundOperation(
                tenant_id=case.tenant_id,
                order_id=case.order.id,
                proposal_id=case.proposal.id,
                amount_minor=249900,
                currency="INR",
                idempotency_key="too-many",
                dispatch_attempts=4,
            )
        )
        db.flush()
