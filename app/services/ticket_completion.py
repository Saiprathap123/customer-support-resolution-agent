"""Verify ticket completion independently of an already confirmed financial operation."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.models import AuditEvent, RefundStatus, RunStatus, SyncStatus, TicketStatus
from app.providers.client import MockProviderClient
from app.providers.contracts import ProviderError, TicketReceipt, TicketUpdate
from app.schemas.tickets import TicketView
from app.services.refunds import RefundConflict, lock_refund


def _matches(receipt: TicketReceipt | None, expected: TicketUpdate) -> bool:
    return receipt is not None and all(
        getattr(receipt, name) == value for name, value in expected.model_dump().items()
    )


def sync_refund_ticket(
    db: Session,
    identity: Identity,
    operation_id: UUID,
    provider: MockProviderClient,
) -> TicketView:
    with db.begin():
        access, operation, context = lock_refund(db, identity, operation_id)
        if operation.status != RefundStatus.SUCCEEDED:
            raise RefundConflict("REFUND_NOT_CONFIRMED")
        if context.ticket.provider_sync_status == SyncStatus.SUCCEEDED:
            return TicketView.model_validate(context.ticket)
        whole, remainder = divmod(operation.amount_minor, 100)
        intent = TicketUpdate(
            tenant_id=operation.tenant_id,
            ticket_id=context.ticket.id,
            idempotency_key=f"ticket_refund_{operation.id.hex}",
            status=TicketStatus.RESOLVED,
            message=(
                f"Your refund of INR {whole}.{remainder:02d} was confirmed by the payment provider."
            ),
        )
        actor = access.binding_id
    # All transport runs after commit. An update receipt alone is not current-state verification.
    confirmed, code = False, "TICKET_STATE_UNCONFIRMED"
    try:
        existing = provider.get_ticket(intent.tenant_id, intent.ticket_id)
        if not _matches(existing, intent):
            receipt = provider.update_ticket(intent)
            if not _matches(receipt, intent):
                raise RefundConflict("TICKET_RECEIPT_MISMATCH")
        confirmed = _matches(provider.get_ticket(intent.tenant_id, intent.ticket_id), intent)
    except ProviderError as exc:
        code = exc.code.value
    except RefundConflict as exc:
        code = exc.code
    with db.begin():
        _, operation, context = lock_refund(db, identity, operation_id)
        # A concurrent successful synchronization is never undone by a late failed response.
        if context.ticket.provider_sync_status == SyncStatus.SUCCEEDED:
            return TicketView.model_validate(context.ticket)
        context.ticket.provider_sync_status = (
            SyncStatus.SUCCEEDED if confirmed else SyncStatus.FAILED
        )
        if confirmed:
            context.ticket.status = TicketStatus.RESOLVED
            context.run.status = RunStatus.COMPLETED
            context.run.completed_at = max(datetime.now(UTC), context.run.started_at)
        db.add(
            AuditEvent(
                tenant_id=operation.tenant_id,
                run_id=context.run.id,
                actor=f"binding:{actor}",
                event_type="ticket_sync_verified" if confirmed else "ticket_sync_unconfirmed",
                redacted_payload={
                    "operation_id": str(operation.id),
                    "error_code": None if confirmed else code,
                },
            )
        )
        db.flush()
        return TicketView.model_validate(context.ticket)
