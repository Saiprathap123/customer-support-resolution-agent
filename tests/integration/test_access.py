from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.auth.access import (
    AccessDenied,
    OrderNotFound,
    read_order,
    require_reviewer,
    resolve_access,
)
from app.auth.tokens import Identity
from app.db.models import AccessBinding, AccessRole
from tests.integration.helpers import migration_config

pytestmark = pytest.mark.postgres
ISSUER = "https://test.us.auth0.com/"


def bind(db, case, *, role=AccessRole.CUSTOMER, subject="user-1", tenant=None, customer=None):
    binding = AccessBinding(
        issuer=ISSUER,
        subject=subject,
        tenant_id=tenant or case.tenant_id,
        role=role,
        customer_id=(customer or case.customer.id) if role == AccessRole.CUSTOMER else None,
    )
    db.add(binding)
    db.flush()
    return binding


def test_customer_can_read_only_owned_order(db, case):
    bind(db, case)
    identity = Identity(issuer=ISSUER, subject="user-1")
    assert read_order(db, identity, case.order.id).id == case.order.id
    bind(db, case, subject="other", customer=case.other_customer.id)
    for order_id in (case.order.id, uuid4()):
        with pytest.raises(OrderNotFound):
            read_order(db, Identity(issuer=ISSUER, subject="other"), order_id)


@pytest.mark.parametrize("role", [AccessRole.SUPPORT, AccessRole.REVIEWER])
def test_staff_read_is_scoped_to_tenant(db, case, role):
    bind(db, case, role=role)
    assert (
        read_order(db, Identity(issuer=ISSUER, subject="user-1"), case.order.id).id == case.order.id
    )
    bind(db, case, role=role, tenant=uuid4(), subject="other-tenant")
    with pytest.raises(OrderNotFound):
        read_order(db, Identity(issuer=ISSUER, subject="other-tenant"), case.order.id)


def test_unknown_and_wrong_issuer_fail_closed(db, case):
    bind(db, case)
    for identity in (
        Identity(issuer=ISSUER, subject="unknown"),
        Identity(issuer="https://other.us.auth0.com/", subject="user-1"),
    ):
        with pytest.raises(AccessDenied):
            resolve_access(db, identity)


def test_disable_is_seen_even_in_reused_session(db, case):
    binding = bind(db, case)
    identity = Identity(issuer=ISSUER, subject="user-1")
    assert resolve_access(db, identity).role == AccessRole.CUSTOMER
    binding.enabled = False
    db.flush()
    with pytest.raises(AccessDenied):
        resolve_access(db, identity)


@pytest.mark.parametrize("role", list(AccessRole))
def test_only_reviewer_passes_reviewer_guard(db, case, role):
    bind(db, case, role=role)
    identity = Identity(issuer=ISSUER, subject="user-1")
    if role == AccessRole.REVIEWER:
        assert require_reviewer(db, identity).role == role
    else:
        with pytest.raises(AccessDenied):
            require_reviewer(db, identity)


def test_binding_cannot_link_customer_from_another_tenant(db, case):
    with pytest.raises(IntegrityError), db.begin_nested():
        bind(db, case, tenant=uuid4())


def test_one_identity_cannot_have_two_memberships(db, case):
    bind(db, case)
    with pytest.raises(IntegrityError), db.begin_nested():
        bind(db, case, tenant=uuid4(), role=AccessRole.REVIEWER)
    assert len(db.scalars(select(AccessBinding)).all()) == 1


@pytest.mark.parametrize("role,customer", [(AccessRole.CUSTOMER, None), (AccessRole.SUPPORT, True)])
def test_role_and_customer_binding_must_agree(db, case, role, customer):
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            AccessBinding(
                issuer=ISSUER,
                subject="invalid",
                tenant_id=case.tenant_id,
                role=role,
                customer_id=case.customer.id if customer else None,
            )
        )
        db.flush()


def test_downgrade_refuses_to_discard_runless_audit_evidence(schema_factory):
    from alembic import command

    with schema_factory() as engine, engine.begin() as connection:
        config = migration_config(connection)
        command.upgrade(config, "head")
        original_revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
        connection.execute(
            text(
                "INSERT INTO audit_events (id, tenant_id, actor, event_type) "
                "VALUES (:id, :tenant_id, 'operator_cli', 'access_granted')"
            ),
            {"id": uuid4(), "tenant_id": uuid4()},
        )
        with pytest.raises(IntegrityError), connection.begin_nested():
            command.downgrade(config, "0001_business_schema")
        assert connection.scalar(text("SELECT count(*) FROM audit_events")) == 1
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == original_revision
        )
