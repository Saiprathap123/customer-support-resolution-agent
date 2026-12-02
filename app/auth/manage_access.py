"""Explicit local operator action: python -m app.auth.manage_access --help."""

import argparse
import json
import sys
from collections.abc import Sequence

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.provision import GrantRequest, ProvisioningError, provision
from app.auth.tokens import Identity
from app.config import Settings
from app.db.models import AccessRole
from app.db.session import make_engine


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview or apply an explicit local identity binding"
    )
    parser.add_argument("--subject", required=True, help="Verified subject returned by /auth/me")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--role", required=True, choices=[role.value for role in AccessRole])
    parser.add_argument("--customer-id", default=None)
    parser.add_argument(
        "--disable", action="store_true", help="Disable an existing matching binding"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Commit binding and audit event together"
    )
    args = parser.parse_args(argv)
    try:
        settings = Settings()
        if not settings.auth0_domain or not 1 <= len(args.subject) <= 200:
            raise ValueError("Configured issuer and bounded subject are required")
        identity = Identity(issuer=f"https://{settings.auth0_domain}/", subject=args.subject)
        request = GrantRequest(
            tenant_id=args.tenant_id, role=args.role, customer_id=args.customer_id
        )
    except (ValidationError, ValueError, OSError, UnicodeError):
        print(
            "Invalid configuration or grant arguments; check issuer, role and IDs", file=sys.stderr
        )
        return 2
    if not args.apply:
        print(
            json.dumps(
                {
                    "mode": "preview_not_database_validated",
                    "action": "disable" if args.disable else "grant",
                    "issuer": identity.issuer,
                    "subject": identity.subject,
                    **request.model_dump(mode="json"),
                }
            )
        )
        return 0
    engine = make_engine(settings)
    try:
        with Session(engine) as db, db.begin():
            binding = provision(db, identity, request, disable=args.disable)
            report = {
                "binding_id": str(binding.id),
                "enabled": binding.enabled,
                "role": binding.role.value,
                "tenant_id": str(binding.tenant_id),
            }
        print(json.dumps({"mode": "applied", **report}))
        return 0
    except ProvisioningError as error:
        print(str(error), file=sys.stderr)
        return 2
    except SQLAlchemyError:
        print(
            "Could not confirm database completion; rerun the same command safely", file=sys.stderr
        )
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
