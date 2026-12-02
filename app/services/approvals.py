"""Human authorization only. No reservations, provider calls or refund execution."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.access import AccessContext, AccessDenied, require_reviewer, resolve_access
from app.auth.tokens import Identity
from app.db.models import (
    AccessBinding,
    AccessRole,
    ActionProposal,
    Approval,
    ApprovalDecision,
    AuditEvent,
    Order,
    ProposalStatus,
    RunStatus,
    Ticket,
    WorkflowRun,
)
from app.schemas.approvals import (
    ApprovalCheck,
    ApprovalCode,
    ApprovalPage,
    ApprovalQuery,
    ApprovalRequest,
    ApprovalState,
    ApprovalView,
    ReviewerDecision,
)
from app.schemas.eligibility import Outcome, Timestamp
from app.services.assessments import validated_proposal
from app.services.eligibility import evaluate_refund
from app.services.refund_facts import digest, load_refund_facts
from app.services.tickets import scoped_tickets

LIFETIME = timedelta(hours=24)


class ApprovalNotFound(Exception):
    pass


class ApprovalConflict(Exception):
    def __init__(self, code: ApprovalCode) -> None:
        self.code = code
        super().__init__(code.value)


@dataclass(frozen=True)
class ApprovalOutcome:
    approval: ApprovalView | None
    created: bool = False
    error: ApprovalCode | None = None


@dataclass(frozen=True)
class LockedProposal:
    proposal: ActionProposal
    run: WorkflowRun
    ticket: Ticket
    order: Order
    approval: Approval | None


def utc_now() -> datetime:
    return datetime.now(UTC)


def _time(now: datetime | None) -> datetime:
    return TypeAdapter(Timestamp).validate_python(now if now is not None else utc_now())


def _scope(access: AccessContext):
    return select(WorkflowRun.id).where(
        WorkflowRun.tenant_id == access.tenant_id,
        WorkflowRun.ticket_id.in_(scoped_tickets(access).with_only_columns(Ticket.id)),
    )


def _records(db: Session, access: AccessContext, approval_id: UUID):
    row = db.execute(
        select(Approval, ActionProposal, WorkflowRun)
        .join(ActionProposal, Approval.proposal_id == ActionProposal.id)
        .join(WorkflowRun, ActionProposal.run_id == WorkflowRun.id)
        .where(
            Approval.id == approval_id,
            Approval.tenant_id == access.tenant_id,
            ActionProposal.run_id.in_(_scope(access)),
        )
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise ApprovalNotFound()
    return row


def lock_proposal(db: Session, access: AccessContext, proposal_id: UUID) -> LockedProposal:
    proposal = db.scalar(
        select(ActionProposal)
        .where(
            ActionProposal.id == proposal_id,
            ActionProposal.tenant_id == access.tenant_id,
            ActionProposal.run_id.in_(_scope(access)),
        )
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        raise ApprovalNotFound()
    order = db.scalar(
        select(Order)
        .where(Order.tenant_id == access.tenant_id, Order.id == proposal.order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    run = db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.tenant_id == access.tenant_id, WorkflowRun.id == proposal.run_id)
        .execution_options(populate_existing=True)
    )
    ticket = (
        db.scalar(
            scoped_tickets(access)
            .where(Ticket.id == run.ticket_id, Ticket.order_id == order.id)
            .with_for_update()
        )
        if run and order
        else None
    )
    if ticket is None:
        raise ApprovalNotFound()
    proposal = db.scalar(
        select(ActionProposal)
        .where(ActionProposal.tenant_id == access.tenant_id, ActionProposal.id == proposal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    approval = db.scalar(
        select(Approval)
        .where(Approval.tenant_id == access.tenant_id, Approval.proposal_id == proposal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return LockedProposal(proposal, run, ticket, order, approval)


def lock_actor(db: Session, access: AccessContext) -> None:
    current = db.scalar(
        select(AccessBinding.id)
        .where(
            AccessBinding.id == access.binding_id,
            AccessBinding.tenant_id == access.tenant_id,
            AccessBinding.enabled.is_(True),
            AccessBinding.role == access.role,
            AccessBinding.customer_id == access.customer_id,
        )
        .with_for_update(read=True)
    )
    if current is None:
        raise AccessDenied()


def _actor_ids(db: Session, context: LockedProposal, approval: Approval | None) -> set[UUID]:
    queries = [
        select(AuditEvent.actor).where(
            AuditEvent.tenant_id == context.proposal.tenant_id,
            AuditEvent.run_id == context.run.id,
            AuditEvent.event_type == "refund_assessed",
        )
    ]
    if approval is not None:
        queries.append(
            select(AuditEvent.actor).where(
                AuditEvent.tenant_id == approval.tenant_id,
                AuditEvent.run_id == context.run.id,
                AuditEvent.event_type == "approval_requested",
                AuditEvent.redacted_payload["approval_id"].astext == str(approval.id),
            )
        )
    actors = set()
    for query in queries:
        rows = db.scalars(query).all()
        if len(rows) != 1 or not rows[0].startswith("binding:"):
            raise ApprovalConflict(ApprovalCode.FORMAT)
        try:
            actors.add(UUID(rows[0].removeprefix("binding:")))
        except ValueError:
            raise ApprovalConflict(ApprovalCode.FORMAT) from None
    known = db.scalars(
        select(AccessBinding.id).where(
            AccessBinding.tenant_id == context.proposal.tenant_id, AccessBinding.id.in_(actors)
        )
    ).all()
    if set(known) != actors:
        raise ApprovalConflict(ApprovalCode.FORMAT)
    return actors


def _fresh(db: Session, context: LockedProposal, now: datetime) -> bool:
    payload = validated_proposal(context.proposal)
    facts = load_refund_facts(db, context.ticket, context.order)
    result = evaluate_refund(facts, now=now)
    return (
        digest(facts.model_dump(mode="json")) == payload.evidence_hash
        and result.outcome == Outcome.ELIGIBLE
        and result.amount_minor == context.proposal.amount_minor
        and result.policy_document_id == context.proposal.policy_document_id
    )


def _state(approval: Approval, proposal: ActionProposal, now: datetime) -> ApprovalState:
    if proposal.status == ProposalStatus.PROCESSING:
        return ApprovalState.PROCESSING
    if proposal.status == ProposalStatus.EXECUTED:
        return ApprovalState.EXECUTED
    if proposal.status == ProposalStatus.INVALIDATED:
        return ApprovalState.INVALIDATED
    if approval.decision == ApprovalDecision.REJECTED or proposal.status == ProposalStatus.REJECTED:
        return ApprovalState.REJECTED
    if now >= approval.expires_at or proposal.status == ProposalStatus.EXPIRED:
        return ApprovalState.EXPIRED
    return ApprovalState(approval.decision.value)


def _view(
    approval: Approval, proposal: ActionProposal, run: WorkflowRun, now: datetime
) -> ApprovalView:
    payload = validated_proposal(proposal)
    try:
        reviewer = UUID(approval.reviewer_id) if approval.reviewer_id else None
    except ValueError:
        raise ApprovalConflict(ApprovalCode.FORMAT) from None
    return ApprovalView(
        id=approval.id,
        proposal_id=proposal.id,
        run_id=run.id,
        ticket_id=run.ticket_id,
        order_id=proposal.order_id,
        amount_minor=proposal.amount_minor,
        currency=proposal.currency,
        payload_hash=proposal.payload_hash,
        evidence_hash=payload.evidence_hash,
        decision=approval.decision,
        state=_state(approval, proposal, now),
        requested_at=approval.created_at,
        expires_at=approval.expires_at,
        reviewer_binding_id=reviewer,
        decided_at=approval.decided_at,
    )


def _audit(
    db: Session, context: LockedProposal, actor: UUID, event_type: str, **details: str
) -> None:
    db.add(
        AuditEvent(
            tenant_id=context.proposal.tenant_id,
            run_id=context.run.id,
            actor=f"binding:{actor}",
            event_type=event_type,
            redacted_payload={
                "proposal_id": str(context.proposal.id),
                "payload_hash": context.proposal.payload_hash,
                **details,
            },
        )
    )


def refuse_approval(
    db: Session, context: LockedProposal, actor: UUID, code: ApprovalCode, now: datetime
) -> ApprovalOutcome:
    if context.proposal.status in (ProposalStatus.PENDING, ProposalStatus.APPROVED):
        context.proposal.status = (
            ProposalStatus.EXPIRED if code == ApprovalCode.EXPIRED else ProposalStatus.INVALIDATED
        )
        context.run.status = (
            RunStatus.EXPIRED if code == ApprovalCode.EXPIRED else RunStatus.ESCALATED
        )
        context.run.completed_at = now if code == ApprovalCode.EXPIRED else None
        _audit(
            db,
            context,
            actor,
            "approval_expired" if code == ApprovalCode.EXPIRED else "proposal_invalidated",
            reason_code=code.value,
        )
        db.flush()
    return ApprovalOutcome(
        approval=_view(context.approval, context.proposal, context.run, now)
        if context.approval
        else None,
        error=code,
    )


def request_approval(
    db: Session,
    identity: Identity,
    proposal_id: UUID,
    request: ApprovalRequest,
    *,
    now: datetime | None = None,
) -> ApprovalOutcome:
    access = resolve_access(db, identity)
    if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
        raise AccessDenied()
    context = lock_proposal(db, access, proposal_id)
    lock_actor(db, access)
    validated_proposal(context.proposal)
    if request.expected_payload_hash != context.proposal.payload_hash:
        raise ApprovalConflict(ApprovalCode.HASH_MISMATCH)
    moment = _time(now)
    if context.approval is not None:
        if context.proposal.status in (ProposalStatus.PROCESSING, ProposalStatus.EXECUTED):
            return ApprovalOutcome(_view(context.approval, context.proposal, context.run, moment))
        if context.approval.decision == ApprovalDecision.REJECTED:
            return ApprovalOutcome(_view(context.approval, context.proposal, context.run, moment))
        if moment >= context.approval.expires_at:
            return refuse_approval(db, context, access.binding_id, ApprovalCode.EXPIRED, moment)
        if context.proposal.status not in (ProposalStatus.PENDING, ProposalStatus.APPROVED):
            raise ApprovalConflict(ApprovalCode.NOT_PENDING)
        if not _fresh(db, context, moment):
            return refuse_approval(db, context, access.binding_id, ApprovalCode.STALE, _time(now))
        moment = _time(now)
        if moment >= context.approval.expires_at:
            return refuse_approval(db, context, access.binding_id, ApprovalCode.EXPIRED, moment)
        return ApprovalOutcome(_view(context.approval, context.proposal, context.run, moment))
    if context.proposal.status != ProposalStatus.PENDING:
        raise ApprovalConflict(ApprovalCode.NOT_PENDING)
    _actor_ids(db, context, None)
    if not _fresh(db, context, moment):
        return refuse_approval(db, context, access.binding_id, ApprovalCode.STALE, _time(now))
    moment = _time(now)
    approval = Approval(
        tenant_id=access.tenant_id,
        proposal_id=proposal_id,
        payload_hash=context.proposal.payload_hash,
        created_at=moment,
        expires_at=moment + LIFETIME,
    )
    db.add(approval)
    db.flush()
    _audit(db, context, access.binding_id, "approval_requested", approval_id=str(approval.id))
    db.flush()
    return ApprovalOutcome(_view(approval, context.proposal, context.run, moment), created=True)


def decide_approval(
    db: Session,
    identity: Identity,
    approval_id: UUID,
    request: ReviewerDecision,
    *,
    now: datetime | None = None,
) -> ApprovalOutcome:
    access = require_reviewer(db, identity)
    approval, _, _ = _records(db, access, approval_id)
    context = lock_proposal(db, access, approval.proposal_id)
    lock_actor(db, access)
    approval = context.approval
    if approval is None or approval.id != approval_id:
        raise ApprovalNotFound()
    validated_proposal(context.proposal)
    if (
        approval.payload_hash != context.proposal.payload_hash
        or request.expected_payload_hash != approval.payload_hash
    ):
        raise ApprovalConflict(ApprovalCode.HASH_MISMATCH)
    if access.binding_id in _actor_ids(db, context, approval):
        raise AccessDenied()
    moment = _time(now)
    if approval.decision == ApprovalDecision.REJECTED:
        if request.decision != "rejected" or approval.reviewer_id != str(access.binding_id):
            raise ApprovalConflict(ApprovalCode.RECORDED)
        return ApprovalOutcome(_view(approval, context.proposal, context.run, moment))
    if moment >= approval.expires_at:
        return refuse_approval(db, context, access.binding_id, ApprovalCode.EXPIRED, moment)
    if context.proposal.status not in (ProposalStatus.PENDING, ProposalStatus.APPROVED):
        raise ApprovalConflict(ApprovalCode.NOT_PENDING)
    if not _fresh(db, context, moment):
        return refuse_approval(db, context, access.binding_id, ApprovalCode.STALE, _time(now))
    moment = _time(now)
    if moment >= approval.expires_at:
        return refuse_approval(db, context, access.binding_id, ApprovalCode.EXPIRED, moment)
    if approval.decision != ApprovalDecision.PENDING:
        if approval.decision.value != request.decision or approval.reviewer_id != str(
            access.binding_id
        ):
            raise ApprovalConflict(ApprovalCode.RECORDED)
        return ApprovalOutcome(_view(approval, context.proposal, context.run, moment))
    if moment < approval.created_at or approval.expires_at != approval.created_at + LIFETIME:
        raise ApprovalConflict(ApprovalCode.FORMAT)
    approval.decision = ApprovalDecision(request.decision)
    approval.reviewer_id, approval.decided_at = str(access.binding_id), moment
    context.proposal.status = ProposalStatus(request.decision)
    context.run.status = (
        RunStatus.APPROVED if request.decision == "approved" else RunStatus.REJECTED
    )
    context.run.completed_at = moment if request.decision == "rejected" else None
    _audit(
        db,
        context,
        access.binding_id,
        "approval_decided",
        approval_id=str(approval.id),
        decision=request.decision,
    )
    db.flush()
    return ApprovalOutcome(_view(approval, context.proposal, context.run, moment))


def get_approval(
    db: Session, identity: Identity, approval_id: UUID, *, now: datetime | None = None
) -> ApprovalView:
    access = resolve_access(db, identity)
    approval, proposal, run = _records(db, access, approval_id)
    return _view(approval, proposal, run, _time(now))


def list_approvals(
    db: Session, identity: Identity, query: ApprovalQuery, *, now: datetime | None = None
) -> ApprovalPage:
    access = require_reviewer(db, identity)
    moment = _time(now)
    statement = (
        select(Approval, ActionProposal, WorkflowRun)
        .join(ActionProposal, Approval.proposal_id == ActionProposal.id)
        .join(WorkflowRun, ActionProposal.run_id == WorkflowRun.id)
    )
    statement = statement.where(
        Approval.tenant_id == access.tenant_id, ActionProposal.run_id.in_(_scope(access))
    )
    if query.decision is not None:
        statement = statement.where(Approval.decision == query.decision)
    if query.active_only:
        statement = statement.where(
            Approval.expires_at > moment,
            ActionProposal.status.in_((ProposalStatus.PENDING, ProposalStatus.APPROVED)),
        )
    rows = db.execute(
        statement.order_by(Approval.created_at, Approval.id)
        .offset(query.offset)
        .limit(query.limit + 1)
        .execution_options(populate_existing=True)
    ).all()
    return ApprovalPage(
        items=[_view(*row, moment) for row in rows[: query.limit]],
        limit=query.limit,
        offset=query.offset,
        has_more=len(rows) > query.limit,
    )


def check_approval(
    db: Session, identity: Identity, approval_id: UUID, *, now: datetime | None = None
) -> ApprovalCheck:
    access = resolve_access(db, identity)
    recorded, _, _ = _records(db, access, approval_id)
    context = lock_proposal(db, access, recorded.proposal_id)
    lock_actor(db, access)
    approval, proposal = context.approval, context.proposal
    if approval is None or approval.id != approval_id:
        raise ApprovalNotFound()
    moment = _time(now)
    check = approval_authority(db, context, moment)
    if not check.valid:
        return check
    if not _fresh(db, context, moment):
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.STALE)
    moment = _time(now)
    if moment >= approval.expires_at:
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.EXPIRED)
    if moment < approval.decided_at:
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.FORMAT)
    return ApprovalCheck(valid=True, reason_code=ApprovalCode.VALID)


def approval_authority(
    db: Session,
    context: LockedProposal,
    moment: datetime,
    *,
    allow_processing: bool = False,
) -> ApprovalCheck:
    """Validate current human authority under the caller's locks; financial facts checked separately."""
    approval, proposal = context.approval, context.proposal
    if approval is None:
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.PENDING)
    state = _state(approval, proposal, moment)
    reason = {
        ApprovalState.EXECUTED: ApprovalCode.EXECUTED,
        ApprovalState.INVALIDATED: ApprovalCode.STALE,
        ApprovalState.REJECTED: ApprovalCode.REJECTED,
        ApprovalState.EXPIRED: ApprovalCode.EXPIRED,
        ApprovalState.PENDING: ApprovalCode.PENDING,
        ApprovalState.PROCESSING: ApprovalCode.IN_USE,
    }.get(state)
    if reason is not None and not (allow_processing and state == ApprovalState.PROCESSING):
        return ApprovalCheck(valid=False, reason_code=reason)
    allowed = (
        (ProposalStatus.APPROVED, ProposalStatus.PROCESSING)
        if allow_processing
        else (ProposalStatus.APPROVED,)
    )
    if moment >= approval.expires_at:
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.EXPIRED)
    if (
        proposal.status not in allowed
        or approval.decision != ApprovalDecision.APPROVED
        or approval.payload_hash != proposal.payload_hash
        or approval.decided_at is None
        or not approval.created_at <= approval.decided_at < approval.expires_at
        or approval.decided_at > moment
        or approval.expires_at != approval.created_at + LIFETIME
    ):
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.FORMAT)
    try:
        reviewer = UUID(approval.reviewer_id)
    except (ValueError, TypeError):
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.FORMAT)
    active = db.scalar(
        select(AccessBinding.id)
        .where(
            AccessBinding.id == reviewer,
            AccessBinding.tenant_id == proposal.tenant_id,
            AccessBinding.role == AccessRole.REVIEWER,
            AccessBinding.enabled.is_(True),
        )
        .with_for_update(read=True)
    )
    if active is None:
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.REVOKED)
    if reviewer in _actor_ids(db, context, approval):
        return ApprovalCheck(valid=False, reason_code=ApprovalCode.FORMAT)
    return ApprovalCheck(valid=True, reason_code=ApprovalCode.VALID)
