"""Preview offline; --run evaluates in a migrated, rolled-back PostgreSQL test schema."""

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from evals.run_retrieval import evaluate, load_dataset, seed_evaluation


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument(
        "--require-all-correct",
        action="store_true",
        help="Also fail on natural-language accuracy misses",
    )
    args = parser.parse_args(argv)
    if not 2 <= args.repeats <= 100:
        parser.error("--repeats must be between 2 and 100")
    try:
        dataset = load_dataset()
    except (OSError, ValueError, ValidationError):
        print("EVALUATION_DATA_INVALID: cannot load frozen cases.", file=sys.stderr)
        return 2
    if not args.run:
        print(
            json.dumps(
                {
                    "mode": "preview",
                    "dataset": dataset.version,
                    "cases": len(dataset.cases),
                    "provider_calls": 0,
                    "groups": dict(Counter(f"{c.split}/{c.style}" for c in dataset.cases)),
                }
            )
        )
        return 0
    try:
        url = make_url(os.environ.get("TEST_DATABASE_URL", ""))
        if url.drivername != "postgresql+psycopg" or not (url.database or "").endswith("_test"):
            raise ValueError("Test database required")
    except (ValueError, SQLAlchemyError):
        print(
            "Set TEST_DATABASE_URL to a PostgreSQL psycopg database ending in _test; "
            "application DATABASE_URL/.env are never used.",
            file=sys.stderr,
        )
        return 2
    root = Path(__file__).resolve().parents[1]
    if not (root / "alembic.ini").is_file() or not (root / "migrations/env.py").is_file():
        print("Run --run from a repository checkout containing migrations.", file=sys.stderr)
        return 2
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 3})
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = "eval_retrieval_" + uuid4().hex
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                # Exclude public: no application tables can be resolved accidentally.
                connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                config = Config(str(root / "alembic.ini"))
                config.set_main_option("script_location", str(root / "migrations"))
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
                with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
                    seed_evaluation(db)
                    report = evaluate(db, dataset, repeats=args.repeats)
            finally:
                # Transactional DDL and synthetic rows vanish even on a failed evaluation.
                transaction.rollback()
    except (SQLAlchemyError, ValueError, ValidationError):
        print(
            "EVALUATION_FAILED: check test database, migrations and frozen corpus.", file=sys.stderr
        )
        return 2
    finally:
        engine.dispose()
    print(json.dumps(report, indent=2))
    passed = all(report["summary"]["gates"].values())
    return 0 if passed and (not args.require_all_correct or report["all_cases_correct"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
