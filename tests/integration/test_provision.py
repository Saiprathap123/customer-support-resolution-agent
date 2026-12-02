import pytest
from sqlalchemy import func, select

from app.auth.provision import GrantRequest, ProvisioningError, provision
from app.auth.tokens import Identity
from app.db.models import AccessBinding, AccessRole, AuditEvent

pytestmark = pytest.mark.postgres


def test_explicit_grant_and_disable_are_audited_once(db, case):
    identity = Identity(issuer="https://test.us.auth0.com/", subject="new-user")
    request = GrantRequest(
        tenant_id=case.tenant_id, role=AccessRole.CUSTOMER, customer_id=case.customer.id
    )
    binding = provision(db, identity, request)
    assert provision(db, identity, request).id == binding.id
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1
    provision(db, identity, request, disable=True)
    provision(db, identity, request, disable=True)
    assert not db.get(AccessBinding, binding.id).enabled
    events = db.scalars(select(AuditEvent).order_by(AuditEvent.created_at)).all()
    assert {event.event_type for event in events} == {"access_granted", "access_disabled"}
    assert all(event.run_id is None for event in events)
    assert all(event.actor == "operator_cli" for event in events)
    assert "new-user" not in str([event.redacted_payload for event in events])


def test_existing_identity_cannot_be_rebound_or_reenabled(db, case):
    identity = Identity(issuer="https://test.us.auth0.com/", subject="new-user")
    request = GrantRequest(
        tenant_id=case.tenant_id, role=AccessRole.CUSTOMER, customer_id=case.customer.id
    )
    provision(db, identity, request)
    with pytest.raises(ProvisioningError):
        provision(db, identity, GrantRequest(tenant_id=case.tenant_id, role=AccessRole.REVIEWER))
    provision(db, identity, request, disable=True)
    with pytest.raises(ProvisioningError):
        provision(db, identity, request)


def test_wrong_tenant_customer_is_rejected_without_writes(db, case):
    from uuid import uuid4

    with pytest.raises(ProvisioningError):
        provision(
            db,
            Identity(issuer="https://test.us.auth0.com/", subject="new-user"),
            GrantRequest(tenant_id=uuid4(), role=AccessRole.CUSTOMER, customer_id=case.customer.id),
        )
    assert not db.scalars(select(AccessBinding)).all()
    assert not db.scalars(select(AuditEvent)).all()


def test_audit_and_binding_rollback_together(db, case):
    with pytest.raises(RuntimeError), db.begin_nested():
        provision(
            db,
            Identity(issuer="https://test.us.auth0.com/", subject="new-user"),
            GrantRequest(tenant_id=case.tenant_id, role=AccessRole.SUPPORT),
        )
        raise RuntimeError("simulate failure before commit")
    assert not db.scalars(select(AccessBinding)).all()
    assert not db.scalars(select(AuditEvent)).all()
