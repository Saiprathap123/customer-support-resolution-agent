from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.providers.contracts import (
    ErrorCode,
    PaymentRecord,
    ProviderError,
    RefundRequest,
    TicketUpdate,
)
from mock_services.store import ProviderStore


@pytest.fixture
def provider(tmp_path):
    path = tmp_path / "providers.sqlite3"
    store = ProviderStore(path)
    payment = PaymentRecord(
        tenant_id=uuid4(),
        order_id=uuid4(),
        payment_reference="payment-1",
        captured_amount_minor=5000,
    )
    store.seed_payment(payment)
    request = RefundRequest(
        tenant_id=payment.tenant_id,
        order_id=payment.order_id,
        payment_reference=payment.payment_reference,
        idempotency_key="refund:stable-key",
        amount_minor=4000,
    )
    return store, payment, request, path


def test_refund_key_payload_and_restart_are_durable(provider):
    store, _, request, path = provider
    receipt = store.refund(request)
    reopened = ProviderStore(path)
    assert reopened.refund(request) == receipt
    assert reopened.lookup_refund(request.tenant_id, request.idempotency_key) == receipt
    with pytest.raises(ProviderError) as error:
        reopened.refund(request.model_copy(update={"amount_minor": 3000}))
    assert error.value.code == ErrorCode.IDEMPOTENCY_CONFLICT
    assert store.refund_count() == 1


def test_concurrent_duplicate_requests_create_one_refund(provider):
    store, _, request, _ = provider
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(store.refund, [request] * 8))
    assert all(result == results[0] for result in results)
    assert store.refund_count() == 1


def test_provider_enforces_captured_balance_and_payment_identity(provider):
    store, payment, request, _ = provider
    store.refund(request)
    for changed in (
        {"amount_minor": 2000, "idempotency_key": "another"},
        {"order_id": uuid4(), "idempotency_key": "wrong-order"},
    ):
        with pytest.raises(ProviderError):
            store.refund(request.model_copy(update=changed))
    assert store.lookup_refund(uuid4(), request.idempotency_key) is None
    assert store.refund_count() == 1
    store.seed_payment(payment.model_copy(update={"captured_amount_minor": 99999}))
    with pytest.raises(ProviderError):
        store.refund(
            request.model_copy(update={"amount_minor": 2000, "idempotency_key": "still-capped"})
        )


def test_ticket_updates_are_idempotent_and_isolated(provider):
    store, payment, _, path = provider
    update = TicketUpdate(
        tenant_id=payment.tenant_id,
        ticket_id=uuid4(),
        idempotency_key="update-1",
        status="resolved",
        message="Synthetic result verified",
    )
    result = store.update_ticket(update)
    assert ProviderStore(path).update_ticket(update) == result
    with pytest.raises(ProviderError):
        store.update_ticket(update.model_copy(update={"message": "different"}))
    assert store.get_ticket(update.tenant_id, update.ticket_id) == result
    assert store.get_ticket(uuid4(), update.ticket_id) is None
    newer = update.model_copy(update={"idempotency_key": "update-2", "message": "Newer message"})
    latest = store.update_ticket(newer)
    store.update_ticket(update)
    assert store.get_ticket(update.tenant_id, update.ticket_id) == latest


def test_concurrent_distinct_keys_cannot_exceed_payment(provider):
    store, _, request, _ = provider

    def attempt(index):
        try:
            store.refund(request.model_copy(update={"idempotency_key": f"distinct-{index}"}))
            return True
        except ProviderError as error:
            assert error.code == ErrorCode.AMOUNT_EXCEEDED
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(8)))
    assert sum(results) == 1
    assert store.refund_count() == 1


@pytest.mark.parametrize("amount", [0, -1, True, 1.5, "100", 2**63])
def test_contract_rejects_invalid_minor_units(provider, amount):
    request = provider[2].model_dump() | {"amount_minor": amount}
    with pytest.raises(ValidationError):
        RefundRequest(**request)


@pytest.mark.parametrize("key", [".", ".."])
def test_every_accepted_key_must_remain_reconcilable(provider, key):
    with pytest.raises(ValidationError):
        RefundRequest(**(provider[2].model_dump() | {"idempotency_key": key}))
