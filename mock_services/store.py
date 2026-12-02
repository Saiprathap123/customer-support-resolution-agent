import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from app.providers.contracts import (
    ErrorCode,
    PaymentRecord,
    ProviderError,
    RefundReceipt,
    RefundRequest,
    Shipment,
    TicketReceipt,
    TicketUpdate,
)


class ProviderStore:
    """Independent SQLite transactions model a durable external provider ledger."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fixtures (
                    tenant TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY (tenant, kind, key)
                );
                CREATE TABLE IF NOT EXISTS operations (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
                    payload TEXT NOT NULL, receipt TEXT NOT NULL, resource_id TEXT NOT NULL,
                    payment_reference TEXT, amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
                    UNIQUE (tenant, kind, key)
                );
                CREATE INDEX IF NOT EXISTS ix_operations_resource
                    ON operations (tenant, kind, resource_id, sequence DESC);
            """)

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def seed_payment(self, record: PaymentRecord) -> None:
        self._seed("payment", record.tenant_id, record.payment_reference, record.model_dump_json())

    def seed_shipment(self, record: Shipment) -> None:
        self._seed("shipment", record.tenant_id, str(record.order_id), record.model_dump_json())

    def _seed(self, kind: str, tenant: UUID, key: str, payload: str) -> None:
        with self._connection(write=True) as db:
            db.execute(
                "INSERT INTO fixtures VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (str(tenant), kind, key, payload),
            )

    def get_shipment(self, tenant: UUID, order_id: UUID) -> Shipment | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT payload FROM fixtures WHERE tenant=? AND kind='shipment' AND key=?",
                (str(tenant), str(order_id)),
            ).fetchone()
        return Shipment.model_validate_json(row[0]) if row else None

    @staticmethod
    def _existing(
        db: sqlite3.Connection, tenant: UUID, kind: str, key: str, payload: str
    ) -> str | None:
        row = db.execute(
            "SELECT payload, receipt FROM operations WHERE tenant=? AND kind=? AND key=?",
            (str(tenant), kind, key),
        ).fetchone()
        if row is not None:
            if row["payload"] != payload:
                raise ProviderError(ErrorCode.IDEMPOTENCY_CONFLICT)
            return row["receipt"]
        return None

    def refund(self, request: RefundRequest) -> RefundReceipt:
        payload = request.model_dump_json()
        with self._connection(write=True) as db:
            existing = self._existing(
                db, request.tenant_id, "refund", request.idempotency_key, payload
            )
            if existing is not None:
                return RefundReceipt.model_validate_json(existing)
            row = db.execute(
                "SELECT payload FROM fixtures WHERE tenant=? AND kind='payment' AND key=?",
                (str(request.tenant_id), request.payment_reference),
            ).fetchone()
            if row is None:
                raise ProviderError(ErrorCode.NOT_FOUND)
            payment = PaymentRecord.model_validate_json(row[0])
            if payment.order_id != request.order_id or payment.currency != request.currency:
                raise ProviderError(ErrorCode.PAYMENT_MISMATCH)
            refunded = db.execute(
                "SELECT coalesce(sum(amount_minor), 0) FROM operations "
                "WHERE tenant=? AND kind='refund' AND payment_reference=?",
                (str(request.tenant_id), request.payment_reference),
            ).fetchone()[0]
            if request.amount_minor > payment.captured_amount_minor - refunded:
                raise ProviderError(ErrorCode.AMOUNT_EXCEEDED)
            receipt = RefundReceipt(
                **request.model_dump(),
                provider_reference=f"mock_refund_{uuid4().hex}",
                status="succeeded",
            )
            db.execute(
                "INSERT INTO operations (tenant, kind, key, payload, receipt, resource_id, "
                "payment_reference, amount_minor) "
                "VALUES (?, 'refund', ?, ?, ?, ?, ?, ?)",
                (
                    str(request.tenant_id),
                    request.idempotency_key,
                    payload,
                    receipt.model_dump_json(),
                    str(request.order_id),
                    request.payment_reference,
                    request.amount_minor,
                ),
            )
        return receipt

    def lookup_refund(self, tenant: UUID, key: str) -> RefundReceipt | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT receipt FROM operations WHERE tenant=? AND kind='refund' AND key=?",
                (str(tenant), key),
            ).fetchone()
        return RefundReceipt.model_validate_json(row[0]) if row else None

    def update_ticket(
        self, request: TicketUpdate, *, only_if_absent: bool = False
    ) -> TicketReceipt:
        payload = request.model_dump_json()
        with self._connection(write=True) as db:
            if only_if_absent:
                row = db.execute(
                    "SELECT receipt FROM operations WHERE tenant=? AND kind='ticket' "
                    "AND resource_id=? "
                    "ORDER BY sequence DESC LIMIT 1",
                    (str(request.tenant_id), str(request.ticket_id)),
                ).fetchone()
                if row is not None:
                    return TicketReceipt.model_validate_json(row[0])
            existing = self._existing(
                db, request.tenant_id, "ticket", request.idempotency_key, payload
            )
            if existing is not None:
                return TicketReceipt.model_validate_json(existing)
            receipt = TicketReceipt(
                **request.model_dump(), provider_reference=f"mock_ticket_{request.ticket_id.hex}"
            )
            db.execute(
                "INSERT INTO operations (tenant, kind, key, payload, receipt, resource_id, "
                "amount_minor) "
                "VALUES (?, 'ticket', ?, ?, ?, ?, 0)",
                (
                    str(request.tenant_id),
                    request.idempotency_key,
                    payload,
                    receipt.model_dump_json(),
                    str(request.ticket_id),
                ),
            )
        return receipt

    def get_ticket(self, tenant: UUID, ticket_id: UUID) -> TicketReceipt | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT receipt FROM operations WHERE tenant=? AND kind='ticket' AND resource_id=? "
                "ORDER BY sequence DESC LIMIT 1",
                (str(tenant), str(ticket_id)),
            ).fetchone()
        return TicketReceipt.model_validate_json(row[0]) if row else None

    def refund_count(self) -> int:
        with self._connection() as db:
            return db.execute("SELECT count(*) FROM operations WHERE kind='refund'").fetchone()[0]
