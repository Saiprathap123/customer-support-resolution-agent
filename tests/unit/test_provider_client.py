import httpx
import pytest
from fastapi.testclient import TestClient

from app.providers.client import MockProviderClient
from app.providers.contracts import ErrorCode, ProviderError, TicketUpdate
from mock_services.config import MockSettings, Mode
from mock_services.main import create_app


def bridge(server):
    def send(request):
        response = server.request(
            request.method,
            request.url.raw_path.decode(),
            content=request.content,
            headers={"Content-Type": "application/json"},
        )
        return httpx.Response(response.status_code, content=response.content)

    return httpx.MockTransport(send)


def test_client_round_trips_all_provider_contracts(mock_data):
    store, request, path = mock_data
    with TestClient(create_app(MockSettings(_env_file=None, state_path=path))) as server:
        with MockProviderClient(transport=bridge(server)) as client:
            receipt = client.refund(request)
            assert client.lookup_refund(request) == receipt
            assert (
                client.get_shipment(request.tenant_id, request.order_id).order_id
                == request.order_id
            )
            update = TicketUpdate(
                tenant_id=request.tenant_id,
                ticket_id=request.order_id,
                idempotency_key="ticket-1",
                status="resolved",
                message="Verified",
            )
            assert client.update_ticket(update) == client.get_ticket(
                update.tenant_id, update.ticket_id
            )
    assert store.refund_count() == 1


def test_unknown_outcome_can_be_reconciled_without_new_write(mock_data):
    store, request, path = mock_data
    settings = MockSettings(_env_file=None, state_path=path, payments_mode=Mode.UNCERTAIN)
    with (
        TestClient(create_app(settings)) as server,
        MockProviderClient(transport=bridge(server)) as client,
    ):
        with pytest.raises(ProviderError) as error:
            client.refund(request)
        assert error.value.code == ErrorCode.OUTCOME_UNKNOWN and error.value.outcome_unknown
        assert client.lookup_refund(request).amount_minor == request.amount_minor
    assert store.refund_count() == 1


@pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.ConnectError])
def test_client_does_not_retry_or_disclose_transport_details(mock_data, error_type):
    calls = []

    def send(request):
        calls.append(True)
        raise error_type("private credentials")

    with MockProviderClient(transport=httpx.MockTransport(send)) as client:
        with pytest.raises(ProviderError) as error:
            client.refund(mock_data[1])
    assert len(calls) == 1
    assert error.value.outcome_unknown
    assert "private" not in str(error.value)


def test_wrong_receipt_is_not_accepted_as_refund_success(mock_data):
    store, request, _ = mock_data
    receipt = store.refund(request).model_dump(mode="json") | {"amount_minor": 1}
    with MockProviderClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=receipt))
    ) as client:
        with pytest.raises(ProviderError) as error:
            client.refund(request)
    assert error.value.code == ErrorCode.INVALID_RESPONSE and error.value.outcome_unknown


@pytest.mark.parametrize("field", ["status", "currency"])
def test_success_requires_explicit_provider_evidence(mock_data, field):
    store, request, _ = mock_data
    payload = store.refund(request).model_dump(mode="json")
    payload.pop(field)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    with MockProviderClient(transport=transport) as client, pytest.raises(ProviderError) as error:
        client.refund(request)
    assert error.value.code == ErrorCode.INVALID_RESPONSE and error.value.outcome_unknown


def test_uncertain_not_found_is_not_a_confirmed_missing_lookup(mock_data):
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            404,
            json={
                "code": "NOT_FOUND",
                "outcome_unknown": True,
            },
        )
    )
    with MockProviderClient(transport=transport) as client, pytest.raises(ProviderError) as error:
        client.lookup_refund(mock_data[1])
    assert error.value.outcome_unknown


def test_status_code_mismatch_cannot_confirm_write_rejection(mock_data):
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            503,
            json={
                "code": "PROVIDER_REJECTED",
                "outcome_unknown": False,
            },
        )
    )
    with MockProviderClient(transport=transport) as client, pytest.raises(ProviderError) as error:
        client.refund(mock_data[1])
    assert error.value.code == ErrorCode.INVALID_RESPONSE and error.value.outcome_unknown


@pytest.mark.parametrize("fault", ["decoding", "nested_json"])
def test_malformed_transport_and_json_errors_are_typed(mock_data, fault):
    def send(request):
        if fault == "decoding":
            raise httpx.DecodingError("private response data")
        return httpx.Response(200, content=b"[" * 5000 + b"0" + b"]" * 5000)

    with (
        MockProviderClient(transport=httpx.MockTransport(send)) as client,
        pytest.raises(ProviderError) as error,
    ):
        client.refund(mock_data[1])
    assert error.value.code == ErrorCode.INVALID_RESPONSE and error.value.outcome_unknown
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "url", ["https://example.com", "http://127.0.0.1.evil.test", "file:///tmp/data"]
)
def test_mock_client_cannot_target_a_real_provider(url):
    with pytest.raises(ValueError):
        MockProviderClient(base_url=url)
