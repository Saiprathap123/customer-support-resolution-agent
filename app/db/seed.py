"""Development-only record insertion; never resets business state or calls providers."""

from dataclasses import dataclass

from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.db.demo_data import build_demo_records

# Serialize this seed command, not application traffic. PostgreSQL releases the lock
# automatically on commit, rollback or connection loss.
SEED_LOCK_ID = 82470191


class SeedConflict(Exception):
    pass


@dataclass(frozen=True)
class SeedReport:
    inserted: int
    skipped: int
    inserted_by_table: dict[str, int]


def seed_database(engine: Engine) -> SeedReport:
    """Insert missing demo rows atomically; preserve existing rows and reject tenant collisions.

    The caller supplies a migrated development/test engine. A natural-key conflict raises
    SQLAlchemy's IntegrityError and rolls back the complete attempt. The command is not
    a data-repair or reset tool. Existing state may differ from its original demo scenario.
    """
    inserted = skipped = 0
    tables: dict[str, int] = {}
    records = build_demo_records()
    with Session(engine) as session, session.begin():
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        session.execute(select(func.pg_advisory_xact_lock(SEED_LOCK_ID)))
        for record in records:
            existing = session.get(type(record), record.id)
            if existing is not None:
                if existing.tenant_id != record.tenant_id:
                    raise SeedConflict("A demo record ID belongs to another tenant")
                skipped += 1
                continue
            session.add(record)
            # Explicit ordering handles foreign keys without adding ORM relationships
            # solely for a small local seeding command.
            session.flush()
            inserted += 1
            table = record.__tablename__
            tables[table] = tables.get(table, 0) + 1
    return SeedReport(inserted=inserted, skipped=skipped, inserted_by_table=tables)
