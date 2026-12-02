import pytest

from mock_services.store import ProviderStore

pytestmark = pytest.mark.postgres


def test_application_rollback_cannot_erase_provider_evidence(db, case, mock_data):
    store, request, path = mock_data
    original = case.ticket.summary
    # Direct store invocation tests independent persistence, not network orchestration.
    # Application services must commit before making future external HTTP calls.
    with pytest.raises(RuntimeError), db.begin_nested():
        case.ticket.summary = "Simulated later application write"
        db.flush()
        receipt = store.refund(request)
        raise RuntimeError("application transaction failed")
    db.refresh(case.ticket)
    assert case.ticket.summary == original
    assert ProviderStore(path).lookup_refund(request.tenant_id, request.idempotency_key) == receipt
