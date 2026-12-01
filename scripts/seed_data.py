"""Preview with no database; pass --apply to insert demo records into development/test."""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.db.demo_data import DEMO_TENANT_ID, DEMO_TIME, SCENARIOS, build_demo_records, demo_id
from app.db.seed import SeedConflict, seed_database
from app.db.session import make_engine


def preview() -> dict:
    return {
        "mode": "preview",
        "dataset": "demo-v1",
        "tenant_id": str(DEMO_TENANT_ID),
        "fixture_time": DEMO_TIME.isoformat(),
        "tables": dict(Counter(row.__tablename__ for row in build_demo_records())),
        "scenarios": [
            {
                "slug": case.slug,
                "order_id": str(demo_id("orders", case.slug)),
                "ticket_id": str(demo_id("tickets", case.slug)),
                "customer_id": str(demo_id("customers", str(case.customer))),
                "category": case.category.value,
            }
            for case in SCENARIOS
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply", action="store_true", help="Insert missing demo rows in one transaction"
    )
    mode.add_argument(
        "--preview", action="store_true", help="Print fixture manifest without DB access"
    )
    args = parser.parse_args(argv)
    if not args.apply:
        print(json.dumps(preview(), indent=2))
        return 0
    try:
        settings = Settings()
    except (ValidationError, UnicodeError, OSError):
        print(
            "Invalid application configuration; check environment variables and .env.",
            file=sys.stderr,
        )
        return 2
    engine = make_engine(settings)
    try:
        report = seed_database(engine)
    except (SQLAlchemyError, SeedConflict):
        # Driver/validation errors may contain connection details or record values.
        print(
            "SEED_FAILED: could not confirm completion. Check migrations, connectivity "
            "and conflicting seed identities, then rerun safely. "
            "Existing rows are never overwritten.",
            file=sys.stderr,
        )
        return 1
    finally:
        engine.dispose()
    print(json.dumps({"mode": "applied", "dataset": "demo-v1", **asdict(report)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
