from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.demo_data import DEMO_TENANT_ID, DEMO_TIME, build_demo_records, demo_id
from app.db.models import AccessBinding, AccessRole
from app.main import create_app


@pytest.fixture
def assessment_client(db, assessment_case, auth_settings, signed_token, jwks_server, monkeypatch):
    connection = db.connection()
    opened = []

    def session(engine):
        opened.append(True)
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr("app.api.dependencies.Session", session)
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token({"role": "reviewer"})
        yield client, assessment_case, opened


@pytest.fixture
def committed_assessment_case(schema_factory):
    from alembic import command
    from sqlalchemy.orm import Session

    from app.db.seed import seed_database
    from tests.integration.helpers import migration_config

    identity = Identity(issuer="https://test-tenant.us.auth0.com/", subject="auth0|test-user")
    with schema_factory() as engine:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), "head")
        seed_database(engine)
        with Session(engine) as db, db.begin():
            db.add(
                AccessBinding(
                    tenant_id=DEMO_TENANT_ID,
                    issuer=identity.issuer,
                    subject=identity.subject,
                    role=AccessRole.CUSTOMER,
                    customer_id=demo_id("customers", "1"),
                )
            )
        yield SimpleNamespace(
            engine=engine,
            identity=identity,
            now=DEMO_TIME,
            ticket_id=demo_id("tickets", "eligible_refund"),
        )


@pytest.fixture
def assessment_case(db):
    for record in build_demo_records():
        db.add(record)
        db.flush()
    binding = AccessBinding(
        tenant_id=DEMO_TENANT_ID,
        issuer="https://test-tenant.us.auth0.com/",
        subject="auth0|test-user",
        role=AccessRole.CUSTOMER,
        customer_id=demo_id("customers", "1"),
    )
    db.add(binding)
    db.flush()
    return SimpleNamespace(
        binding=binding,
        tenant_id=DEMO_TENANT_ID,
        now=DEMO_TIME,
        ticket_id=demo_id("tickets", "eligible_refund"),
        order_id=demo_id("orders", "eligible_refund"),
        identity=Identity(issuer=binding.issuer, subject=binding.subject),
    )
