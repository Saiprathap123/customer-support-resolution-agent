import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Order, RefundOperation
from app.schemas.refunds import RefundCommand
from app.services.refund_workflow import execute_refund, reconcile_refund, retry_refund

pytestmark = pytest.mark.postgres


def run_execute(case, state, client):
    with Session(case.engine) as db:
        state.db = db
        return execute_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            client,
            now=case.now,
        )


def test_execution_commits_before_http_and_replay_never_pays_again(refund_case, payment_simulator):
    state, client, store = payment_simulator
    case = refund_case
    first = run_execute(case, state, client)
    replay = run_execute(case, state, client)
    assert first.operation.status.value == "succeeded"
    assert first.operation == replay.operation and state.writes == store.refund_count() == 1


def test_uncertain_success_is_recovered_after_expiry_without_new_write(
    refund_case, payment_simulator
):
    case = refund_case
    state, client, store = payment_simulator
    state.mode = "uncertain"
    pending = run_execute(case, state, client).operation
    assert pending.status.value == "pending_reconciliation"
    with Session(case.engine) as db:
        state.db = db
        recovered = reconcile_refund(db, case.identity, pending.id, client).operation
    assert recovered.status.value == "succeeded" and state.writes == store.refund_count() == 1


def test_confirmed_missing_lookup_does_not_release_funds_and_retry_keeps_key(
    refund_case, payment_simulator
):
    case = refund_case
    state, client, store = payment_simulator
    state.mode = "timeout"
    pending = run_execute(case, state, client).operation
    with Session(case.engine) as db:
        state.db = db
        missing = reconcile_refund(db, case.identity, pending.id, client).operation
    assert missing.status.value == "pending_reconciliation" and store.refund_count() == 0
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900
    state.mode = "success"
    with Session(case.engine) as db:
        state.db = db
        result = retry_refund(
            db,
            case.identity,
            pending.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            client,
            now=case.now,
        ).operation
    assert result.idempotency_key == pending.idempotency_key
    assert result.dispatch_attempts == 2 and result.status.value == "succeeded"
    assert state.writes == 2 and store.refund_count() == 1


def test_crash_after_provider_write_is_recoverable_from_persisted_key(
    refund_case, payment_simulator, monkeypatch
):
    import app.services.refund_workflow as workflow

    case = refund_case
    state, client, store = payment_simulator
    original = workflow.settle_refund

    def crash(*args, **kwargs):
        raise RuntimeError("synthetic crash before local receipt commit")

    monkeypatch.setattr(workflow, "settle_refund", crash)
    with pytest.raises(RuntimeError):
        run_execute(case, state, client)
    monkeypatch.setattr(workflow, "settle_refund", original)
    with Session(case.engine) as db:
        operation = db.scalar(select(RefundOperation))
        operation_id = operation.id
        assert operation.status.value == "submitted"
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900
    with Session(case.engine) as db:
        state.db = db
        result = reconcile_refund(db, case.identity, operation_id, client).operation
    assert result.status.value == "succeeded" and state.writes == store.refund_count() == 1
