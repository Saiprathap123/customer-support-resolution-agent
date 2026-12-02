"""Seed the standalone simulator explicitly; never reset accepted operations."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence

from pydantic import ValidationError

from app.db.demo_data import build_demo_records
from app.db.models import Delivery, Payment, PaymentStatus, Ticket
from app.providers.contracts import PaymentRecord, Shipment, TicketUpdate
from mock_services.config import MockSettings
from mock_services.store import ProviderStore


def seed_provider(store: ProviderStore) -> dict[str, int]:
    counts = {"payments": 0, "shipments": 0, "tickets": 0}
    for record in build_demo_records():
        if isinstance(record, Payment):
            store.seed_payment(
                PaymentRecord(
                    tenant_id=record.tenant_id,
                    order_id=record.order_id,
                    payment_reference=record.provider_reference,
                    captured_amount_minor=record.amount_minor
                    if record.status == PaymentStatus.CAPTURED
                    else 0,
                    currency=record.currency,
                )
            )
            counts["payments"] += 1
        elif isinstance(record, Delivery):
            store.seed_shipment(
                Shipment(
                    tenant_id=record.tenant_id,
                    order_id=record.order_id,
                    tracking_reference=record.tracking_reference,
                    status=record.status,
                    delivered_at=record.delivered_at,
                )
            )
            counts["shipments"] += 1
        elif isinstance(record, Ticket):
            update = TicketUpdate(
                tenant_id=record.tenant_id,
                ticket_id=record.id,
                idempotency_key=f"seed:{record.id}",
                status=record.status,
                message="Synthetic support ticket",
            )
            # Do not replay an initial state over later operator/provider updates.
            if store.get_ticket(record.tenant_id, record.id) is None:
                store.update_ticket(update)
            counts["tickets"] += 1
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preview or seed local synthetic provider state")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = MockSettings()
        if not args.apply:
            counts = Counter(type(record).__name__ for record in build_demo_records())
            print(
                json.dumps(
                    {
                        "mode": "preview",
                        "payments": counts["Payment"],
                        "shipments": counts["Delivery"],
                        "tickets": counts["Ticket"],
                    }
                )
            )
            return 0
        counts = seed_provider(ProviderStore(settings.state_path))
        print(json.dumps({"mode": "applied", "records_checked": counts}))
        return 0
    except (ValidationError, OSError, UnicodeError):
        print("Invalid or unreadable mock configuration/state path", file=sys.stderr)
        return 2
    except sqlite3.Error:
        print(
            "Mock state could not be initialized; inspect configuration and retry", file=sys.stderr
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
