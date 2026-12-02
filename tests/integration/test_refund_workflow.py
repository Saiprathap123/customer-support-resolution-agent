from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ActionProposal, Order, RefundOperation
from app.providers.client import MockProviderClient
from app.providers.contracts import PaymentRecord
from app.schemas.refunds import RefundCommand
from app.services.refund_workflow import execute_refund, reconcile_refund, retry_refund
from mock_services.store import ProviderStore

pytestmark = pytest.mark.postgres


@pytest.fixture
def payment_simulator(refund_case, tmp_path):
    case = refund_case
    store = ProviderStore(tmp_path / "external-payments.sqlite3")
    with Session(case.engine) as db:
        payment = db.get(ActionProposal, case.proposal.id).payload["evidence"]["payments"][0]
    state = SimpleNamespace(mode="success", writes=0, reads=0, db=None)
    # The synthetic tenant comes from the request fixture's protected payload.
    with Session(case.engine) as db:
        tenant = db.get(ActionProposal, case.proposal.id).tenant_id
    store.seed_payment(
        PaymentRecord(
            tenant_id=tenant,
            order_id=case.proposal.order_id,
            payment_reference=payment["provider_reference"],
            captured_amount_minor=249900,
        )
    )

    def handle(request):
        assert state.db is not None and not state.db.in_transaction()
        if request.method == "POST":
            from app.providers.contracts import RefundRequest

            state.writes += 1
            if state.mode == "timeout":
                raise httpx.ReadTimeout("synthetic")
            if state.mode == "rejected":
                return httpx.Response(
                    502, json={"code": "PROVIDER_REJECTED", "outcome_unknown": False}
                )
            result = store.refund(RefundRequest.model_validate_json(request.content))
            if state.mode == "uncertain":
                return httpx.Response(
                    504, json={"code": "OUTCOME_UNKNOWN", "outcome_unknown": True}
                )
        else:
            state.reads += 1
            result = store.lookup_refund(tenant, request.url.path.rsplit("/", 1)[1])
            if result is None:
                return httpx.Response(404, json={"code": "NOT_FOUND", "outcome_unknown": False})
        return httpx.Response(200, json=result.model_dump(mode="json"))

    with MockProviderClient(transport=httpx.MockTransport(handle)) as client:
        yield state, client, store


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
