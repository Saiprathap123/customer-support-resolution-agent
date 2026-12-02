from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.demo_data import DEMO_TENANT_ID, build_demo_records, demo_id
from app.db.models import Base, Customer, PolicyChunk, PolicyDocument, Product, Ticket
from app.db.seed import SeedConflict, seed_database
from tests.integration.helpers import migration_config

pytestmark = pytest.mark.postgres


@pytest.fixture
def seed_engine(schema_factory):
    with schema_factory() as engine:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), "head")
        yield engine


def total_rows(engine: Engine) -> int:
    with engine.connect() as connection:
        return sum(
            connection.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.tables.values()
        )


def test_seed_creates_linked_facts_without_execution_history(seed_engine: Engine) -> None:
    report = seed_database(seed_engine)
    assert report.inserted == len(build_demo_records())
    assert report.skipped == 0
    assert total_rows(seed_engine) == report.inserted
    with Session(seed_engine) as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 8
        for name in (
            "workflow_runs",
            "action_proposals",
            "approvals",
            "refund_operations",
            "audit_events",
        ):
            assert session.scalar(select(func.count()).select_from(Base.metadata.tables[name])) == 0


def test_repeat_seed_preserves_existing_customer_and_ticket_changes(seed_engine: Engine) -> None:
    first = seed_database(seed_engine)
    with Session(seed_engine) as session, session.begin():
        session.get(Customer, demo_id("customers", "1")).name = "Edited demo customer"
        ticket = session.get(Ticket, demo_id("tickets", "eligible_refund"))
        ticket.summary = "Operator added new information"
        ticket.status = "escalated"
    second = seed_database(seed_engine)
    assert second.inserted == 0
    assert second.skipped == first.inserted
    assert total_rows(seed_engine) == first.inserted
    with Session(seed_engine) as session:
        assert session.get(Customer, demo_id("customers", "1")).name == "Edited demo customer"
        ticket = session.get(Ticket, demo_id("tickets", "eligible_refund"))
        assert ticket.summary == "Operator added new information"
        assert ticket.status == "escalated"


def test_constraint_conflict_rolls_back_all_new_records(seed_engine: Engine) -> None:
    document = next(
        row
        for row in build_demo_records()
        if isinstance(row, PolicyDocument) and row.name == "shipping"
    )
    with Session(seed_engine) as session, session.begin():
        session.add(document)
        session.flush()
        session.add(
            PolicyChunk(
                id=uuid4(),
                tenant_id=DEMO_TENANT_ID,
                document_id=document.id,
                section_reference="section_1",
                content="Existing policy text must survive",
            )
        )
    with pytest.raises(IntegrityError):
        seed_database(seed_engine)
    assert total_rows(seed_engine) == 2
    with Session(seed_engine) as session:
        assert session.scalar(select(func.count()).select_from(Customer)) == 0
        assert session.scalar(select(func.count()).select_from(Product)) == 0
        assert session.scalar(select(PolicyChunk.content)) == "Existing policy text must survive"


def test_foreign_tenant_identity_collision_is_rejected_atomically(seed_engine: Engine) -> None:
    with Session(seed_engine) as session, session.begin():
        session.add(
            Customer(
                id=demo_id("customers", "3"),
                tenant_id=uuid4(),
                external_auth_subject="existing-user",
                name="Other tenant customer",
                email="existing@example.test",
            )
        )
    with pytest.raises(SeedConflict, match="tenant"):
        seed_database(seed_engine)
    assert total_rows(seed_engine) == 1


def test_concurrent_seed_runs_create_one_dataset(seed_engine: Engine) -> None:
    with ThreadPoolExecutor(max_workers=2) as executor:
        reports = list(executor.map(lambda _: seed_database(seed_engine), range(2)))
    expected = len(build_demo_records())
    assert sorted(report.inserted for report in reports) == [0, expected]
    assert sorted(report.skipped for report in reports) == [0, expected]
    assert total_rows(seed_engine) == expected
