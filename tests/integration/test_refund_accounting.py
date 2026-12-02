from datetime import timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import ActionProposal, AuditEvent, Order, RefundOperation
from app.providers.contracts import ErrorCode, ProviderError, RefundReceipt
from app.schemas.refunds import RefundCommand
from app.services.refunds import RefundConflict, prepare_refund, settle_refund

pytestmark = pytest.mark.postgres


def reserve(case):
    with Session(case.engine) as db, db.begin():
        return prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            now=case.now,
        )


def test_reservation_is_durable_and_replay_does_not_dispatch_twice(refund_case):
    case = refund_case
    first, replay = reserve(case), reserve(case)
    assert first.created and first.request is not None
    assert not replay.created and replay.request is None
    assert first.operation.id == replay.operation.id
    with Session(case.engine) as db:
        order = db.get(Order, case.proposal.order_id)
        assert order.reserved_amount_minor == first.request.amount_minor
        assert order.refunded_amount_minor == 0
        assert db.get(ActionProposal, case.proposal.id).status.value == "processing"
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 1


def test_success_moves_reserved_to_refunded_exactly_once(refund_case):
    case = refund_case
    plan = reserve(case)
    receipt = RefundReceipt(
        **plan.request.model_dump(), provider_reference="refund-success", status="succeeded"
    )
    for _ in range(2):
        with Session(case.engine) as db, db.begin():
            result = settle_refund(db, plan.operation.id, plan.request, plan.actor, receipt=receipt)
            assert result.status.value == "succeeded"
    with Session(case.engine) as db:
        order = db.get(Order, case.proposal.order_id)
        assert order.reserved_amount_minor == 0
        assert order.refunded_amount_minor == plan.request.amount_minor
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.event_type == "refund_succeeded")
            )
            == 1
        )


@pytest.mark.parametrize("unknown", [False, True])
def test_only_definite_initial_rejection_releases_funds(refund_case, unknown):
    case = refund_case
    plan = reserve(case)
    with Session(case.engine) as db, db.begin():
        result = settle_refund(
            db,
            plan.operation.id,
            plan.request,
            plan.actor,
            failure=ProviderError(ErrorCode.PROVIDER_REJECTED, outcome_unknown=unknown),
        )
    assert result.status.value == ("pending_reconciliation" if unknown else "failed")
    with Session(case.engine) as db:
        order = db.get(Order, case.proposal.order_id)
        assert order.reserved_amount_minor == (plan.request.amount_minor if unknown else 0)
        assert order.refunded_amount_minor == 0


def test_expired_approval_cannot_create_reservation(refund_case):
    case = refund_case
    with Session(case.engine) as db, db.begin():
        result = prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            now=case.now + timedelta(hours=24),
        )
        assert result.error == "APPROVAL_EXPIRED"
    with Session(case.engine) as db:
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 0
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 0


def test_deadline_crossing_final_authority_query_cannot_reserve(refund_case, monkeypatch):
    import app.services.refunds as refunds

    case = refund_case
    moment, calls = [case.now], []
    original = refunds.approval_authority

    def delayed_authority(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(True)
        if len(calls) == 2:
            moment[0] = case.approval.expires_at
        return result

    monkeypatch.setattr("app.services.approvals.utc_now", lambda: moment[0])
    monkeypatch.setattr(refunds, "approval_authority", delayed_authority)
    with Session(case.engine) as db, db.begin():
        plan = prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
        )
        assert plan.error == "APPROVAL_EXPIRED"
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 0


def test_audit_failure_rolls_back_reservation_and_claimed_execution(refund_case):
    case = refund_case

    def fail_audit(db, flush_context, instances):
        for row in db.new:
            if isinstance(row, AuditEvent) and row.event_type == "refund_reserved":
                row.actor = None

    with Session(case.engine) as db:
        event.listen(db, "before_flush", fail_audit)
        with pytest.raises(IntegrityError), db.begin():
            prepare_refund(
                db,
                case.identity,
                case.proposal.id,
                RefundCommand(expected_payload_hash=case.proposal.payload_hash),
                now=case.now,
            )
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 0
        assert db.get(ActionProposal, case.proposal.id).status.value == "approved"
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 0


def test_wrong_hash_cannot_create_any_financial_effect(refund_case):
    case = refund_case
    with Session(case.engine) as db, pytest.raises(RefundConflict), db.begin():
        prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash="a" * 64),
            now=case.now,
        )
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 0


def test_legacy_unknown_dispatch_history_cannot_be_reclassified_as_first_attempt(refund_case):
    case = refund_case
    with Session(case.engine) as db, db.begin():
        legacy = RefundOperation(
            tenant_id=db.get(ActionProposal, case.proposal.id).tenant_id,
            order_id=case.proposal.order_id,
            proposal_id=case.proposal.id,
            amount_minor=249900,
            currency="INR",
            idempotency_key="legacy-key",
            status="submitted",
        )
        db.add(legacy)
        db.get(Order, case.proposal.order_id).reserved_amount_minor = 249900
        db.get(ActionProposal, case.proposal.id).status = "processing"
        db.flush()
        legacy_id = legacy.id
    with (
        Session(case.engine) as db,
        pytest.raises(RefundConflict, match="REFUND_HISTORY_UNSUPPORTED"),
        db.begin(),
    ):
        prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            now=case.now,
            retry_operation_id=legacy_id,
        )
    with Session(case.engine) as db:
        assert db.get(RefundOperation, legacy_id).dispatch_attempts == 0
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900


def test_multiple_dispatches_cannot_release_reservation_on_one_negative_response(refund_case):
    case = refund_case
    plan = reserve(case)
    with Session(case.engine) as db, db.begin():
        second = prepare_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            now=case.now,
            retry_operation_id=plan.operation.id,
        )
        assert second.request == plan.request and second.operation.dispatch_attempts == 2
    with Session(case.engine) as db, db.begin():
        result = settle_refund(
            db,
            plan.operation.id,
            plan.request,
            plan.actor,
            failure=ProviderError(ErrorCode.PROVIDER_REJECTED),
        )
        assert result.status.value == "pending_reconciliation"
    with Session(case.engine) as db:
        assert (
            db.get(Order, case.proposal.order_id).reserved_amount_minor == plan.request.amount_minor
        )


def test_key_conflict_or_wrong_receipt_cannot_release_or_consume_funds(refund_case):
    case = refund_case
    plan = reserve(case)
    with Session(case.engine) as db, db.begin():
        result = settle_refund(
            db,
            plan.operation.id,
            plan.request,
            plan.actor,
            failure=ProviderError(ErrorCode.IDEMPOTENCY_CONFLICT),
        )
        assert result.status.value == "pending_reconciliation"
    receipt = RefundReceipt(
        **plan.request.model_dump(), provider_reference="wrong-receipt", status="succeeded"
    ).model_copy(update={"amount_minor": 1})
    with Session(case.engine) as db, db.begin():
        result = settle_refund(db, plan.operation.id, plan.request, plan.actor, receipt=receipt)
        assert result.error_code == "INVALID_RESPONSE"
    with Session(case.engine) as db:
        order = db.get(Order, case.proposal.order_id)
        assert (
            order.reserved_amount_minor == plan.request.amount_minor
            and order.refunded_amount_minor == 0
        )
