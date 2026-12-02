import json

from app.db.demo_data import DEMO_TENANT_ID, build_demo_records, demo_id
from app.db.models import Ticket, TicketStatus
from app.providers.contracts import RefundRequest
from mock_services.config import MockSettings
from mock_services.seed_data import main, seed_provider
from mock_services.store import ProviderStore


def test_bootstrap_matches_ticket_fixtures_and_preserves_refunds(tmp_path):
    store = ProviderStore(tmp_path / "state.sqlite3")
    assert seed_provider(store) == {"payments": 8, "shipments": 8, "tickets": 8}
    for ticket in (row for row in build_demo_records() if isinstance(row, Ticket)):
        assert store.get_ticket(ticket.tenant_id, ticket.id).status == ticket.status
    request = RefundRequest(
        tenant_id=DEMO_TENANT_ID,
        order_id=demo_id("orders", "eligible_refund"),
        payment_reference="synthetic_payment_eligible_refund",
        amount_minor=1000,
        idempotency_key="sample-refund",
    )
    receipt = store.refund(request)
    seed_provider(store)
    assert store.lookup_refund(request.tenant_id, request.idempotency_key) == receipt
    assert store.refund_count() == 1


def test_preview_does_not_create_state(tmp_path, monkeypatch, capsys):
    path = tmp_path / "never-created.sqlite3"
    monkeypatch.setattr(
        "mock_services.seed_data.MockSettings",
        lambda: MockSettings(_env_file=None, state_path=path),
    )
    assert main([]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "preview"
    assert not path.exists()


def test_interleaved_update_is_not_overwritten_by_bootstrap(tmp_path, monkeypatch):
    store = ProviderStore(tmp_path / "state.sqlite3")
    target = demo_id("tickets", "eligible_refund")
    original_update = store.update_ticket

    def update(request, **kwargs):
        if request.ticket_id == target:
            original_update(
                request.model_copy(
                    update={
                        "idempotency_key": "new-real-update",
                        "status": TicketStatus.RESOLVED,
                        "message": "Newer result",
                    }
                )
            )
        return original_update(request, **kwargs)

    monkeypatch.setattr(store, "update_ticket", update)
    seed_provider(store)
    assert store.get_ticket(DEMO_TENANT_ID, target).status == "resolved"
