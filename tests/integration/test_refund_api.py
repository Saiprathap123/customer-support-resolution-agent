from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.demo_data import demo_id
from app.db.models import AccessBinding, Order, Return, Ticket
from app.main import create_app
from app.providers.client import MockProviderClient

pytestmark = pytest.mark.postgres


@pytest.fixture
def refund_client(
    refund_case, payment_simulator, auth_settings, signed_token, jwks_server, monkeypatch
):
    case = refund_case
    state, _, store = payment_simulator
    state.now = case.now
    monkeypatch.setattr("app.services.approvals.utc_now", lambda: state.now)

    def session(engine):
        state.db = Session(case.engine)
        return state.db

    monkeypatch.setattr("app.api.dependencies.Session", session)
    monkeypatch.setattr(
        "app.api.refunds.MockProviderClient",
        lambda **kwargs: MockProviderClient(
            transport=state.transport,
            **kwargs,
        ),
    )
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token()
        yield client, case, state, store


def start(client, case, **extra):
    return client.post(
        f"/proposals/{case.proposal.id}/refund-operations",
        json={
            "expected_payload_hash": case.proposal.payload_hash,
            **extra,
        },
    )


def test_verified_ticket_completion_is_independent_and_replayable(refund_client):
    client, case, state, store = refund_client
    paid = start(client, case)
    path = paid.headers["location"] + "/sync-ticket"
    completed = client.post(path)
    assert completed.status_code == 200
    assert completed.json()["status"] == "resolved"
    assert completed.json()["provider_sync_status"] == "succeeded"
    assert client.post(path).json() == completed.json()
    assert state.writes == state.ticket_writes == store.refund_count() == 1


def test_unconfirmed_refund_cannot_close_a_ticket(refund_client):
    client, case, state, _ = refund_client
    state.mode = "timeout"
    pending = start(client, case)
    result = client.post(pending.headers["location"] + "/sync-ticket")
    assert result.status_code == 409 and result.json()["error_code"] == "REFUND_NOT_CONFIRMED"
    assert getattr(state, "ticket_writes", 0) == 0 and state.writes == 1


def test_manual_execution_is_replayable_and_does_not_claim_ticket_resolution(refund_client):
    client, case, state, store = refund_client
    first = start(client, case)
    assert first.status_code == 201 and first.json()["status"] == "succeeded"
    assert start(client, case).json() == first.json()
    assert client.get(first.headers["location"]).json() == first.json()
    assert first.headers["cache-control"] == "no-store"
    assert state.writes == store.refund_count() == 1
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).refunded_amount_minor == 249900
        ticket = db.get(Ticket, case.ticket_id)
        assert (
            ticket.status.value == "processing" and ticket.provider_sync_status.value == "pending"
        )


def test_unknown_returns_202_and_reconciliation_records_existing_provider_success(refund_client):
    client, case, state, store = refund_client
    state.mode = "uncertain"
    first = start(client, case)
    assert first.status_code == 202 and first.json()["status"] == "pending_reconciliation"
    state.now += timedelta(days=2)
    with Session(case.engine) as db, db.begin():
        db.get(AccessBinding, case.reviewer_id).enabled = False
    recovered = client.post(first.headers["location"] + "/reconcile")
    assert recovered.status_code == 200 and recovered.json()["status"] == "succeeded"
    assert state.writes == store.refund_count() == 1


def test_expired_retry_keeps_reservation_but_does_not_write_to_provider(refund_client):
    client, case, state, store = refund_client
    state.mode = "timeout"
    first = start(client, case)
    state.now += timedelta(hours=24)
    response = client.post(
        first.headers["location"] + "/retry",
        json={
            "expected_payload_hash": case.proposal.payload_hash,
        },
    )
    assert response.status_code == 409 and response.json()["error_code"] == "APPROVAL_EXPIRED"
    assert state.writes == 1 and store.refund_count() == 0
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900


@pytest.mark.parametrize("gate", ["reviewer_revoked", "changed_evidence", "lookup_timeout"])
def test_retry_cannot_bypass_authority_evidence_or_uncertain_lookup(refund_client, gate):
    from sqlalchemy import select

    client, case, state, store = refund_client
    state.mode = "timeout"
    pending = start(client, case)
    if gate == "lookup_timeout":
        state.lookup_timeout = True
    else:
        with Session(case.engine) as db, db.begin():
            if gate == "reviewer_revoked":
                db.get(AccessBinding, case.reviewer_id).enabled = False
            else:
                db.scalar(
                    select(Return).where(Return.order_id == case.proposal.order_id)
                ).inspection_status = "failed"
    state.mode = "success"
    result = client.post(
        pending.headers["location"] + "/retry",
        json={
            "expected_payload_hash": case.proposal.payload_hash,
        },
    )
    assert result.status_code == (202 if gate == "lookup_timeout" else 409)
    assert state.writes == 1 and state.reads == 1 and store.refund_count() == 0
    with Session(case.engine) as db:
        assert db.get(Order, case.proposal.order_id).reserved_amount_minor == 249900


@pytest.mark.parametrize(
    "extra", [{"amount_minor": 1}, {"idempotency_key": "attacker"}, {"reviewer_id": "someone"}]
)
def test_money_key_and_identity_are_not_caller_supplied(refund_client, extra):
    client, case, state, _ = refund_client
    assert start(client, case, **extra).status_code == 422
    assert state.writes == 0


def test_wrong_customer_and_reviewer_cannot_execute_or_recover(refund_client, signed_token):
    client, case, state, _ = refund_client
    state.mode = "timeout"
    pending = start(client, case)
    path = pending.headers["location"]
    client.headers["Authorization"] = "Bearer " + signed_token({"sub": case.reviewer.subject})
    assert client.get(path).status_code == 200
    assert start(client, case).status_code == 403
    assert client.post(path + "/reconcile").status_code == 403
    client.headers["Authorization"] = "Bearer " + signed_token()
    with Session(case.engine) as db, db.begin():
        binding = db.query(AccessBinding).filter_by(subject=case.identity.subject).one()
        binding.customer_id = demo_id("customers", "2")
    assert client.get(path).status_code == 404
    assert client.post(path + "/reconcile").status_code == 404
    assert state.writes == 1
