"""Transactional financial phases. These functions never call a provider or commit."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.access import AccessContext, AccessDenied, resolve_access
from app.auth.tokens import Identity
from app.db.models import (
    AccessRole,
    ActionProposal,
    AuditEvent,
    Order,
    ProposalStatus,
    RefundOperation,
    RefundStatus,
    RunStatus,
    SyncStatus,
    Ticket,
    TicketStatus,
    WorkflowRun,
)
from app.providers.contracts import ErrorCode, ProviderError, RefundReceipt, RefundRequest
from app.schemas.approvals import ApprovalCode
from app.schemas.eligibility import Outcome
from app.schemas.refunds import RefundCommand, RefundView
from app.services.approvals import (
    LockedProposal,
    _time,
    approval_authority,
    lock_actor,
    lock_proposal,
    refuse_approval,
)
from app.services.assessments import validated_proposal
from app.services.eligibility import evaluate_refund
from app.services.refund_facts import digest, load_refund_facts
from app.services.tickets import scoped_tickets

KEY_NAMESPACE = UUID("b0603346-76c6-4cea-b15a-3a1c2196436c")
TERMINAL = (RefundStatus.SUCCEEDED, RefundStatus.FAILED)


class RefundNotFound(Exception):
    pass


class RefundConflict(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class DispatchPlan:
    operation: RefundView | None
    request: RefundRequest | None = None
    actor: UUID | None = None
    created: bool = False
    error: str | None = None


def _view(operation: RefundOperation, context: LockedProposal) -> RefundView:
    return RefundView(
        **{
            name: getattr(operation, name)
            for name in RefundView.model_fields
            if name not in ("run_id", "ticket_id")
        },
        run_id=context.run.id,
        ticket_id=context.ticket.id,
    )


def _writer(db: Session, identity: Identity) -> AccessContext:
    access = resolve_access(db, identity)
    if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
        raise AccessDenied()
    return access


def _records(db: Session, access: AccessContext, operation_id: UUID):
    row = db.execute(
        select(RefundOperation, ActionProposal, WorkflowRun, Ticket, Order)
        .join(ActionProposal, RefundOperation.proposal_id == ActionProposal.id)
        .join(WorkflowRun, ActionProposal.run_id == WorkflowRun.id)
        .join(Ticket, WorkflowRun.ticket_id == Ticket.id)
        .join(Order, RefundOperation.order_id == Order.id)
        .where(
            RefundOperation.id == operation_id,
            RefundOperation.tenant_id == access.tenant_id,
            Ticket.id.in_(scoped_tickets(access).with_only_columns(Ticket.id)),
        )
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise RefundNotFound()
    operation, proposal, run, ticket, order = row
    return operation, LockedProposal(proposal, run, ticket, order, None)


def _request(operation: RefundOperation, context: LockedProposal) -> RefundRequest:
    payload = validated_proposal(context.proposal)
    if (
        operation.tenant_id != payload.tenant_id
        or operation.order_id != payload.order_id
        or operation.amount_minor != payload.amount_minor
        or operation.currency != payload.currency
    ):
        raise RefundConflict("REFUND_BINDING_INVALID")
    return RefundRequest(
        tenant_id=operation.tenant_id,
        order_id=operation.order_id,
        payment_reference=payload.evidence.payments[0].provider_reference,
        amount_minor=operation.amount_minor,
        currency=operation.currency,
        idempotency_key=operation.idempotency_key,
    )


def _audit(db: Session, context: LockedProposal, actor: UUID, event: str, **details) -> None:
    db.add(
        AuditEvent(
            tenant_id=context.proposal.tenant_id,
            run_id=context.run.id,
            actor=f"binding:{actor}",
            event_type=event,
            redacted_payload={"proposal_id": str(context.proposal.id), **details},
        )
    )


def _fresh(
    db: Session, context: LockedProposal, operation: RefundOperation | None, moment: datetime
) -> bool:
    payload = validated_proposal(context.proposal)
    facts = load_refund_facts(db, context.ticket, context.order)
    if operation is not None:
        own = [item for item in facts.refund_operations if item.id == operation.id]
        if (
            len(own) != 1
            or own[0].status in TERMINAL
            or facts.reserved_amount_minor < operation.amount_minor
        ):
            return False
        # Compare the original evidence after removing ONLY our own durable reservation.
        facts = facts.model_copy(
            update={
                "reserved_amount_minor": facts.reserved_amount_minor - operation.amount_minor,
                "refund_operations": tuple(
                    item for item in facts.refund_operations if item.id != operation.id
                ),
            }
        )
    result = evaluate_refund(facts, now=moment)
    return (
        digest(facts.model_dump(mode="json")) == payload.evidence_hash
        and result.outcome == Outcome.ELIGIBLE
        and result.amount_minor == payload.amount_minor
    )


def prepare_refund(
    db: Session,
    identity: Identity,
    proposal_id: UUID,
    command: RefundCommand,
    *,
    now: datetime | None = None,
    retry_operation_id: UUID | None = None,
) -> DispatchPlan:
    access = _writer(db, identity)
    context = lock_proposal(db, access, proposal_id)
    lock_actor(db, access)
    payload = validated_proposal(context.proposal)
    if command.expected_payload_hash != context.proposal.payload_hash:
        raise RefundConflict("PROPOSAL_HASH_MISMATCH")
    operation = db.scalar(
        select(RefundOperation)
        .where(
            RefundOperation.tenant_id == access.tenant_id,
            RefundOperation.proposal_id == proposal_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if retry_operation_id is not None and (operation is None or operation.id != retry_operation_id):
        raise RefundNotFound()
    if operation is not None and (retry_operation_id is None or operation.status in TERMINAL):
        return DispatchPlan(_view(operation, context))
    if operation is not None and operation.dispatch_attempts == 0:
        raise RefundConflict("REFUND_HISTORY_UNSUPPORTED")
    if operation is not None and operation.dispatch_attempts >= 3:
        raise RefundConflict("REFUND_ATTEMPT_LIMIT")
    moment = _time(now)
    authority = approval_authority(db, context, moment, allow_processing=operation is not None)
    code = authority.reason_code if not authority.valid else None
    if code is None and not _fresh(db, context, operation, moment):
        code = ApprovalCode.STALE
    if code is None:
        authority = approval_authority(
            db, context, _time(now), allow_processing=operation is not None
        )
        code = authority.reason_code if not authority.valid else None
    moment = _time(now)
    if code is None and moment >= context.approval.expires_at:
        code = ApprovalCode.EXPIRED
    if code is None and moment < context.approval.decided_at:
        code = ApprovalCode.FORMAT
    if code is not None:
        if operation is None and code in (ApprovalCode.EXPIRED, ApprovalCode.STALE):
            refuse_approval(db, context, access.binding_id, code, _time(now))
        return DispatchPlan(_view(operation, context) if operation else None, error=code.value)
    created = operation is None
    if created:
        operation = RefundOperation(
            tenant_id=access.tenant_id,
            order_id=payload.order_id,
            proposal_id=proposal_id,
            amount_minor=payload.amount_minor,
            currency=payload.currency,
            idempotency_key="refund_"
            + uuid5(KEY_NAMESPACE, f"{access.tenant_id}:{proposal_id}").hex,
            status=RefundStatus.SUBMITTED,
            dispatch_attempts=1,
            created_at=moment,
        )
        # Validate transport payload BEFORE reserving/committing, including payment reference.
        request = _request(operation, context)
        db.add(operation)
        context.order.reserved_amount_minor += operation.amount_minor
        context.proposal.status = ProposalStatus.PROCESSING
        context.ticket.status = TicketStatus.PROCESSING
        context.ticket.provider_sync_status = SyncStatus.PENDING
    else:
        request = _request(operation, context)
        operation.dispatch_attempts += 1
        operation.status, operation.error_code = RefundStatus.SUBMITTED, None
    context.run.status, context.run.completed_at = RunStatus.PROCESSING, None
    db.flush()
    _audit(
        db,
        context,
        access.binding_id,
        "refund_reserved" if created else "refund_redispatched",
        operation_id=str(operation.id),
        dispatch_attempts=operation.dispatch_attempts,
    )
    db.flush()
    return DispatchPlan(_view(operation, context), request, access.binding_id, created)


def get_refund(db: Session, identity: Identity, operation_id: UUID) -> RefundView:
    operation, context = _records(db, resolve_access(db, identity), operation_id)
    return _view(operation, context)


def lock_refund(
    db: Session,
    identity: Identity,
    operation_id: UUID,
) -> tuple[AccessContext, RefundOperation, LockedProposal]:
    """Current writer authority and order-first locks for nonfinancial follow-up commands."""
    access = _writer(db, identity)
    operation, probe = _records(db, access, operation_id)
    context = lock_proposal(db, access, probe.proposal.id)
    lock_actor(db, access)
    operation = db.scalar(
        select(RefundOperation)
        .where(
            RefundOperation.tenant_id == access.tenant_id,
            RefundOperation.id == operation_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if operation is None:
        raise RefundNotFound()
    return access, operation, context


def recovery_request(
    db: Session, identity: Identity, operation_id: UUID, command: RefundCommand | None = None
) -> DispatchPlan:
    access = _writer(db, identity)
    operation, context = _records(db, access, operation_id)
    if command and command.expected_payload_hash != context.proposal.payload_hash:
        raise RefundConflict("PROPOSAL_HASH_MISMATCH")
    return DispatchPlan(
        _view(operation, context),
        None if operation.status in TERMINAL else _request(operation, context),
        access.binding_id,
    )


def settle_refund(
    db: Session,
    operation_id: UUID,
    expected: RefundRequest,
    actor: UUID,
    *,
    receipt: RefundReceipt | None = None,
    failure: ProviderError | None = None,
    lookup: bool = False,
) -> RefundView:
    """Record external truth after dispatch. No new payment authority is granted here."""
    probe = db.scalar(
        select(RefundOperation).where(
            RefundOperation.tenant_id == expected.tenant_id, RefundOperation.id == operation_id
        )
    )
    if probe is None:
        raise RefundNotFound()
    order = db.scalar(
        select(Order)
        .where(Order.id == probe.order_id, Order.tenant_id == expected.tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    proposal = db.get(ActionProposal, probe.proposal_id)
    run = db.get(WorkflowRun, proposal.run_id)
    ticket = db.scalar(
        select(Ticket)
        .where(Ticket.id == run.ticket_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    proposal = db.scalar(
        select(ActionProposal)
        .where(ActionProposal.id == proposal.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    operation = db.scalar(
        select(RefundOperation)
        .where(RefundOperation.id == operation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    db.refresh(run)
    context = LockedProposal(proposal, run, ticket, order, None)
    if _request(operation, context) != expected:
        raise RefundConflict("REFUND_BINDING_INVALID")
    if operation.status in TERMINAL:
        return _view(operation, context)
    if receipt is not None and any(
        getattr(receipt, key) != value for key, value in expected.model_dump().items()
    ):
        receipt, failure = None, ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=True)
    if order.reserved_amount_minor < operation.amount_minor:
        raise RefundConflict("REFUND_LEDGER_MISMATCH")
    definite = (
        not lookup
        and failure is not None
        and not failure.outcome_unknown
        and failure.code
        in {
            ErrorCode.INVALID_REQUEST,
            ErrorCode.NOT_FOUND,
            ErrorCode.PAYMENT_MISMATCH,
            ErrorCode.AMOUNT_EXCEEDED,
            ErrorCode.PROVIDER_REJECTED,
        }
        and operation.dispatch_attempts == 1
    )
    if receipt is not None:
        order.reserved_amount_minor -= operation.amount_minor
        order.refunded_amount_minor += operation.amount_minor
        operation.status, operation.provider_reference = (
            RefundStatus.SUCCEEDED,
            receipt.provider_reference,
        )
        operation.error_code = None
        proposal.status = ProposalStatus.EXECUTED
        run.status = RunStatus.PROCESSING  # Ticket synchronization is a separate next step.
        event = "refund_succeeded"
    elif definite:
        order.reserved_amount_minor -= operation.amount_minor
        operation.status, operation.error_code = RefundStatus.FAILED, failure.code.value
        proposal.status, run.status = ProposalStatus.INVALIDATED, RunStatus.FAILED
        ticket.status = TicketStatus.ESCALATED
        event = "refund_failed"
    else:
        operation.status = RefundStatus.PENDING_RECONCILIATION
        operation.error_code = failure.code.value if failure else "PROVIDER_REFUND_NOT_FOUND"
        run.status = RunStatus.PENDING_RECONCILIATION
        event = "refund_unconfirmed"
    _audit(
        db,
        context,
        actor,
        event,
        operation_id=str(operation.id),
        error_code=operation.error_code,
        source="lookup" if lookup else "dispatch",
    )
    db.flush()
    return _view(operation, context)
