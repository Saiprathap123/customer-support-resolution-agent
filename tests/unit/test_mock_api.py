from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.providers.contracts import TicketUpdate
from mock_services.config import MockSettings, Mode
from mock_services.main import create_app


@pytest.mark.parametrize("mode", list(Mode))
def test_refund_scenarios_and_restart_reconciliation(mock_data, mode):
    store, request, path = mock_data
    settings = MockSettings(_env_file=None, state_path=path, payments_mode=mode)
    sleeps = []
    with TestClient(create_app(settings, sleep=sleeps.append)) as client:
        response = client.post("/payments/refunds", json=request.model_dump(mode="json"))
        if mode in (Mode.SUCCESS, Mode.DELAY, Mode.DUPLICATE):
            assert response.status_code == 200
        elif mode == Mode.ERROR:
            assert response.status_code == 502
        else:
            assert response.status_code == 504
            assert response.json()["outcome_unknown"]
    expected = 0 if mode in (Mode.ERROR, Mode.TIMEOUT) else 1
    assert store.refund_count() == expected
    with TestClient(create_app(MockSettings(_env_file=None, state_path=path))) as restarted:
        lookup = restarted.get(f"/payments/refunds/{request.tenant_id}/{request.idempotency_key}")
    assert lookup.status_code == (200 if expected else 404)
    assert sleeps == (
        [settings.delay_seconds]
        if mode == Mode.DELAY
        else [settings.timeout_seconds]
        if mode == Mode.TIMEOUT
        else []
    )


@pytest.mark.parametrize("service", ["shipping", "ticketing"])
@pytest.mark.parametrize("mode", [mode for mode in Mode if mode != Mode.UNCERTAIN])
def test_shipping_and_ticketing_fault_modes(mock_data, service, mode):
    store, request, path = mock_data
    settings = MockSettings(_env_file=None, state_path=path, **{f"{service}_mode": mode})
    with TestClient(create_app(settings, sleep=lambda _: None)) as client:
        if service == "shipping":
            response = client.get(f"/shipping/{request.tenant_id}/{request.order_id}")
        else:
            update = TicketUpdate(
                tenant_id=request.tenant_id,
                ticket_id=uuid4(),
                idempotency_key="update-1",
                status="resolved",
                message="Verified",
            )
            response = client.post("/ticketing/updates", json=update.model_dump(mode="json"))
            assert (store.get_ticket(update.tenant_id, update.ticket_id) is not None) == (
                mode not in (Mode.ERROR, Mode.TIMEOUT)
            )
        assert response.status_code == (
            502 if mode == Mode.ERROR else 504 if mode == Mode.TIMEOUT else 200
        )


def test_invalid_payload_has_a_matching_validation_failure_code(mock_data):
    _, request, path = mock_data
    with TestClient(create_app(MockSettings(_env_file=None, state_path=path))) as client:
        response = client.post(
            "/payments/refunds", json=request.model_dump(mode="json") | {"amount_minor": 0}
        )
    assert response.status_code == 422
    assert response.json() == {"code": "INVALID_REQUEST", "outcome_unknown": False}


def test_changed_key_payload_and_foreign_tenant_are_rejected(mock_data):
    _, request, path = mock_data
    with TestClient(create_app(MockSettings(_env_file=None, state_path=path))) as client:
        payload = request.model_dump(mode="json")
        assert client.post("/payments/refunds", json=payload).status_code == 200
        assert (
            client.post("/payments/refunds", json=payload | {"amount_minor": 3000}).status_code
            == 409
        )
        assert (
            client.get(f"/payments/refunds/{uuid4()}/{request.idempotency_key}").status_code == 404
        )
