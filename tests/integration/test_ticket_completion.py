import pytest
from sqlalchemy.orm import Session

from app.db.models import Order, RunStatus, SyncStatus, Ticket, WorkflowRun
from app.providers.contracts import ErrorCode, ProviderError, TicketReceipt
from app.schemas.refunds import RefundCommand
from app.services.refund_workflow import execute_refund
from app.services.ticket_completion import sync_refund_ticket

pytestmark = pytest.mark.postgres


def test_ticket_retry_completes_case_without_another_payment(
    refund_case, payment_simulator, monkeypatch
):
    case = refund_case
    state, provider, _ = payment_simulator
    with Session(case.engine) as db:
        state.db = db
        operation = execute_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            provider,
            now=case.now,
        ).operation
    writes, stored = [], []

    def update(request):
        assert not state.db.in_transaction()
        writes.append(request)
        receipt = TicketReceipt(**request.model_dump(), provider_reference="ticket-success")
        stored[:] = [receipt]
        return receipt

    def read(*args):
        assert not state.db.in_transaction()
        return stored[0] if stored else None

    monkeypatch.setattr(provider, "update_ticket", update)
    monkeypatch.setattr(provider, "get_ticket", read)
    for _ in range(2):
        with Session(case.engine) as db:
            state.db = db
            result = sync_refund_ticket(db, case.identity, operation.id, provider)
            assert result.provider_sync_status == SyncStatus.SUCCEEDED
            assert result.status.value == "resolved"
    assert len(writes) == 1 and state.writes == 1
    with Session(case.engine) as db:
        assert db.get(WorkflowRun, case.proposal.run_id).status == RunStatus.COMPLETED
        assert db.get(Ticket, case.ticket_id).status.value == "resolved"
        assert db.get(Order, case.proposal.order_id).refunded_amount_minor == 249900


@pytest.mark.parametrize("mode", ["lost_response", "wrong_current_state"])
def test_ticket_failure_never_undoes_payment_and_retry_uses_same_intent(
    refund_case,
    payment_simulator,
    monkeypatch,
    mode,
):
    case = refund_case
    state, provider, _ = payment_simulator
    with Session(case.engine) as db:
        state.db = db
        operation = execute_refund(
            db,
            case.identity,
            case.proposal.id,
            RefundCommand(expected_payload_hash=case.proposal.payload_hash),
            provider,
            now=case.now,
        ).operation
    stored, calls = [], []

    def update(request):
        assert not state.db.in_transaction()
        calls.append(request)
        stored[:] = [TicketReceipt(**request.model_dump(), provider_reference="ticket-retry")]
        if mode == "lost_response":
            raise ProviderError(ErrorCode.TIMEOUT, outcome_unknown=True)
        return stored[0]

    def read(*args):
        assert not state.db.in_transaction()
        if not stored:
            return None
        if mode == "wrong_current_state":
            return stored[0].model_copy(update={"message": "Different provider state"})
        return stored[0]

    monkeypatch.setattr(provider, "update_ticket", update)
    monkeypatch.setattr(provider, "get_ticket", read)
    with Session(case.engine) as db:
        state.db = db
        pending = sync_refund_ticket(db, case.identity, operation.id, provider)
        assert pending.provider_sync_status == SyncStatus.FAILED
        assert pending.status.value == "processing"
    if mode == "lost_response":
        with Session(case.engine) as db:
            state.db = db
            recovered = sync_refund_ticket(db, case.identity, operation.id, provider)
            assert recovered.provider_sync_status == SyncStatus.SUCCEEDED
        assert len(calls) == 1
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).refunded_amount_minor == 249900
    assert state.writes == 1
