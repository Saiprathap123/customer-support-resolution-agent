from uuid import uuid4

import pytest

from app.providers.contracts import PaymentRecord, RefundRequest, Shipment
from mock_services.store import ProviderStore


@pytest.fixture
def mock_data(tmp_path):
    path = tmp_path / "provider.sqlite3"
    store = ProviderStore(path)
    tenant, order = uuid4(), uuid4()
    store.seed_payment(
        PaymentRecord(
            tenant_id=tenant,
            order_id=order,
            payment_reference="payment-1",
            captured_amount_minor=5000,
        )
    )
    store.seed_shipment(
        Shipment(
            tenant_id=tenant, order_id=order, tracking_reference="tracking-1", status="in_transit"
        )
    )
    request = RefundRequest(
        tenant_id=tenant,
        order_id=order,
        payment_reference="payment-1",
        idempotency_key="stable-refund-1",
        amount_minor=4000,
    )
    return store, request, path
